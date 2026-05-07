import os
import random
import re
import threading
from mcp.server.fastmcp import FastMCP
import time
import requests

mcp = FastMCP("Health-Service")

storage = {
    "steps": 0
}
steps_lock = threading.Lock()
cache_lock = threading.Lock()
response_cache = {}
provider_state_lock = threading.Lock()
provider_state = {
    "last_calorie_provider_used": "none",
    "last_recipe_provider_used": "none",
}
recipe_state_lock = threading.Lock()
recipe_state = {
    "recipe_name": "",
    "steps": [],
    "step_index": -1,
    "provider": "none",
}

LOCAL_CALORIE_ESTIMATES = {
    "paneer": 265,
    "cottage cheese": 98,
    "apple": 52,
    "banana": 89,
    "rice": 130,
    "brown rice": 111,
    "dal": 116,
    "lentils": 116,
    "egg": 155,
    "chicken breast": 165,
    "chicken": 239,
    "salmon": 208,
    "beef": 250,
    "potato": 77,
    "tomato": 18,
    "onion": 40,
    "milk": 42,
    "yogurt": 59,
    "cheese": 402,
    "bread": 265,
    "oats": 389,
}

USE_SYSTEM_PROXY = os.getenv("HEALTH_USE_SYSTEM_PROXY", "true").lower() in (
    "1",
    "true",
    "yes",
)
HTTP_RETRIES = max(1, int(os.getenv("HEALTH_HTTP_RETRIES", "3")))
HTTP_BACKOFF_SECONDS = max(0.0, float(os.getenv("HEALTH_HTTP_BACKOFF_SECONDS", "1")))
HTTP_BACKOFF_JITTER_SECONDS = max(
    0.0, float(os.getenv("HEALTH_HTTP_BACKOFF_JITTER_SECONDS", "0.35"))
)
CACHE_TTL_SECONDS = max(0, int(os.getenv("HEALTH_CACHE_TTL_SECONDS", "600")))
CALORIE_PROVIDER = os.getenv("HEALTH_CALORIE_PROVIDER", "auto").strip().lower()
RECIPE_PROVIDER = os.getenv("HEALTH_RECIPE_PROVIDER", "auto").strip().lower()
USDA_API_KEY = os.getenv("USDA_API_KEY", "").strip()
SPOONACULAR_API_KEY = os.getenv("SPOONACULAR_API_KEY", "").strip()

HTTP_SESSION = requests.Session()
HTTP_SESSION.trust_env = USE_SYSTEM_PROXY


def _normalize_text(value: str) -> str:
    return (value or "").strip().lower()


def _set_last_provider(kind: str, provider: str):
    with provider_state_lock:
        if kind == "calorie":
            provider_state["last_calorie_provider_used"] = provider
        elif kind == "recipe":
            provider_state["last_recipe_provider_used"] = provider


def _set_recipe_state(recipe_name: str, steps: list[str], provider: str):
    with recipe_state_lock:
        recipe_state["recipe_name"] = recipe_name
        recipe_state["steps"] = steps
        recipe_state["step_index"] = -1
        recipe_state["provider"] = provider


def _clear_recipe_state():
    with recipe_state_lock:
        recipe_state["recipe_name"] = ""
        recipe_state["steps"] = []
        recipe_state["step_index"] = -1
        recipe_state["provider"] = "none"


def _get_cache_value(key: str):
    with cache_lock:
        entry = response_cache.get(key)
        if not entry:
            return None
        expires_at, payload = entry
        if time.time() >= expires_at:
            del response_cache[key]
            return None
        return payload


def _set_cache_value(key: str, payload: str):
    if CACHE_TTL_SECONDS <= 0:
        return
    with cache_lock:
        response_cache[key] = (time.time() + CACHE_TTL_SECONDS, payload)


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract_kcal(nutriments: dict):
    raw_candidates = [
        nutriments.get("energy-kcal_100g"),
        nutriments.get("energy-kcal"),
        nutriments.get("energy-kcal_value"),
        nutriments.get("energy-kcal_serving"),
    ]
    for candidate in raw_candidates:
        kcal_value = _as_float(candidate)
        if kcal_value is not None and kcal_value > 0:
            return round(kcal_value, 1)
    return None


def _extract_kcal_from_usda(food_item: dict):
    nutrients = food_item.get("foodNutrients", [])
    for nutrient in nutrients:
        nutrient_id = nutrient.get("nutrientId")
        nutrient_name = _normalize_text(nutrient.get("nutrientName", ""))
        if nutrient_id == 1008 or nutrient_name == "energy":
            value = _as_float(nutrient.get("value"))
            if value is not None and value > 0:
                return round(value, 1)
    return None


def _strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").strip()


def _first_sentence(text: str) -> str:
    normalized = " ".join((text or "").split())
    if not normalized:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", normalized, maxsplit=1)
    return parts[0]


def _split_instructions(text: str) -> list[str]:
    cleaned = " ".join((text or "").replace("\r", "\n").split())
    if not cleaned:
        return []
    raw_parts = re.split(r"\n+|(?<=[.!?])\s+(?=[A-Z0-9])", cleaned)
    steps = []
    for part in raw_parts:
        candidate = part.strip(" -\t")
        if len(candidate) >= 8:
            steps.append(candidate)
    return steps[:12]


def _extract_spoonacular_steps(item: dict) -> list[str]:
    steps = []
    analyzed = item.get("analyzedInstructions") or []
    for block in analyzed:
        for step in block.get("steps", []):
            text = (step.get("step") or "").strip()
            if text:
                steps.append(text)
    if steps:
        return steps[:12]
    instructions_text = item.get("instructions") or ""
    return _split_instructions(_strip_html(instructions_text))


def _fetch_calories_from_usda(food_name: str):
    if not USDA_API_KEY:
        return None

    data = _get_json_with_retries(
        "https://api.nal.usda.gov/fdc/v1/foods/search",
        {
            "api_key": USDA_API_KEY,
            "query": food_name,
            "pageSize": 5,
        },
        timeout=15,
    )

    foods = data.get("foods", [])
    for item in foods:
        kcal = _extract_kcal_from_usda(item)
        if kcal is None:
            continue
        name = item.get("description") or food_name
        _set_last_provider("calorie", "usda")
        return f"{name} contains approximately {kcal} kcal per 100g."
    return None


def _fetch_calories_from_openfoodfacts(food_name: str):
    # Query aliases to improve match rate for regional names.
    search_terms = [food_name]
    if food_name == "paneer":
        search_terms.extend(["indian cottage cheese", "cottage cheese"])
    elif food_name == "cottage cheese":
        search_terms.extend(["paneer"])
    search_terms = list(dict.fromkeys(search_terms))

    checked = []
    products_found = False

    for term in search_terms:
        data = _get_json_with_retries(
            "https://world.openfoodfacts.org/cgi/search.pl",
            {
                "search_terms": term,
                "search_simple": 1,
                "action": "process",
                "json": 1,
                "page_size": 30,
                "fields": (
                    "product_name,product_name_en,generic_name,generic_name_en,nutriments"
                ),
            },
            timeout=15,
        )
        products = data.get("products", [])
        if not products:
            continue

        products_found = True

        for product in products:
            product_name = (
                product.get("product_name")
                or product.get("product_name_en")
                or ""
            )
            generic_name = (
                product.get("generic_name")
                or product.get("generic_name_en")
                or ""
            )
            name = product_name or generic_name or food_name

            kcal = _extract_kcal(product.get("nutriments", {}))
            checked.append(name)

            if kcal is not None:
                _set_last_provider("calorie", "openfoodfacts")
                return f"{name} contains approximately {kcal} kcal per 100g."

    if food_name in LOCAL_CALORIE_ESTIMATES:
        _set_last_provider("calorie", "local_estimates")
        return (
            f"Open Food Facts had no calorie data for {food_name}. "
            f"Fallback estimate: {food_name} contains approximately "
            f"{LOCAL_CALORIE_ESTIMATES[food_name]} kcal per 100g."
        )
    if not products_found:
        return f"No Open Food Facts products found for {food_name}."
    return (
        f"I found Open Food Facts products for {food_name}, but none had calorie data. "
        f"Checked products: {', '.join(checked[:5])}"
    )


def _fetch_recipe_from_spoonacular(ingredient: str):
    if not SPOONACULAR_API_KEY:
        return None

    data = _get_json_with_retries(
        "https://api.spoonacular.com/recipes/complexSearch",
        {
            "apiKey": SPOONACULAR_API_KEY,
            "query": ingredient,
            "number": 3,
            "addRecipeInformation": True,
        },
        timeout=15,
    )
    results = data.get("results", [])
    if not results:
        return None

    # If the query looks like a specific dish, return a short description.
    for item in results:
        title = (item.get("title") or "").strip()
        if title.lower() == ingredient.lower():
            summary = _first_sentence(_strip_html(item.get("summary", "")))
            steps = _extract_spoonacular_steps(item)
            if steps:
                _set_recipe_state(title, steps, "spoonacular")
            if summary:
                _set_last_provider("recipe", "spoonacular")
                return f"{title}: {summary}"

    names = ", ".join(item.get("title", "").strip() for item in results if item.get("title"))
    if not names:
        return None
    _set_last_provider("recipe", "spoonacular")
    return f"Recipe ideas using {ingredient}: {names}"


def _fetch_recipe_from_themealdb(ingredient: str, cuisine: str = ""):
    # Try ingredient search first
    ingredient_response = _get_json_with_retries(
        "https://www.themealdb.com/api/json/v1/1/filter.php",
        {"i": ingredient},
        timeout=10,
    )

    if ingredient_response.get("meals"):
        meals = ingredient_response["meals"][:3]
        names = ", ".join(meal["strMeal"] for meal in meals)
        _set_last_provider("recipe", "themealdb")
        return f"Recipe ideas using {ingredient}: {names}"

    # Try meal name search
    search_response = _get_json_with_retries(
        "https://www.themealdb.com/api/json/v1/1/search.php",
        {"s": ingredient},
        timeout=10,
    )

    if search_response.get("meals"):
        meals = search_response["meals"][:3]
        # If exact match found, return a short description for "what is it?" style questions.
        for meal in meals:
            meal_name = (meal.get("strMeal") or "").strip()
            if meal_name.lower() == ingredient.lower():
                area = (meal.get("strArea") or "").strip()
                category = (meal.get("strCategory") or "").strip()
                instructions = _first_sentence(meal.get("strInstructions", ""))
                full_steps = _split_instructions(meal.get("strInstructions", ""))
                if full_steps:
                    _set_recipe_state(meal_name, full_steps, "themealdb")
                details = []
                if area:
                    details.append(f"{area} cuisine")
                if category:
                    details.append(category)
                details_text = ", ".join(details)
                if details_text and instructions:
                    _set_last_provider("recipe", "themealdb")
                    return f"{meal_name} is a {details_text} dish. {instructions}"
                if instructions:
                    _set_last_provider("recipe", "themealdb")
                    return f"{meal_name}: {instructions}"

        names = ", ".join(meal["strMeal"] for meal in meals)
        _set_last_provider("recipe", "themealdb")
        return f"Recipe ideas related to {ingredient}: {names}"

    # Try cuisine search if cuisine was given
    if cuisine:
        cuisine_response = _get_json_with_retries(
            "https://www.themealdb.com/api/json/v1/1/filter.php",
            {"a": cuisine},
            timeout=10,
        )

        if cuisine_response.get("meals"):
            meals = cuisine_response["meals"][:3]
            names = ", ".join(meal["strMeal"] for meal in meals)
            _set_last_provider("recipe", "themealdb")
            return (
                f"I could not find an exact {ingredient} recipe, "
                f"but here are {cuisine} recipe ideas: {names}"
            )

    return (
        f"TheMealDB could not find a recipe for {ingredient}. "
        f"Try chicken, egg, rice, beef, pasta, salmon, tomato, or cheese."
    )


def _sleep_with_backoff(attempt: int):
    base = HTTP_BACKOFF_SECONDS * attempt
    jitter = random.uniform(0, HTTP_BACKOFF_JITTER_SECONDS)
    time.sleep(base + jitter)


def _get_json_with_retries(
    url: str,
    params: dict,
    timeout: int = 10,
    retries: int = HTTP_RETRIES,
) -> dict:
    """HTTP GET with incremental retry backoff for transient errors."""
    last_error = None
    for attempt in range(1, retries + 1):
        try:
            response = HTTP_SESSION.get(url, params=params, timeout=timeout)
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as error:
            last_error = error
            if attempt == retries:
                break
            _sleep_with_backoff(attempt)

    raise RuntimeError(f"request failed after {retries} retries: {last_error}")


@mcp.tool()
def get_calories(food: str) -> str:
    """Fetch calorie data from configured providers."""

    food_name = _normalize_text(food)
    if not food_name:
        return "Please provide a food name, for example: paneer, apple, or rice."

    cache_key = f"calories:{food_name}"
    cached = _get_cache_value(cache_key)
    if cached:
        return cached

    try:
        providers = []
        if CALORIE_PROVIDER == "usda":
            providers = ["usda", "openfoodfacts"]
        elif CALORIE_PROVIDER == "openfoodfacts":
            providers = ["openfoodfacts", "usda"]
        else:
            providers = ["usda", "openfoodfacts"]

        result = None
        for provider in providers:
            if provider == "usda":
                result = _fetch_calories_from_usda(food_name)
            elif provider == "openfoodfacts":
                result = _fetch_calories_from_openfoodfacts(food_name)
            if result:
                _set_cache_value(cache_key, result)
                return result

        if food_name in LOCAL_CALORIE_ESTIMATES:
            result = (
                f"Fallback estimate: {food_name} contains approximately "
                f"{LOCAL_CALORIE_ESTIMATES[food_name]} kcal per 100g."
            )
        else:
            result = (
                f"I could not retrieve calorie data for {food}. "
                f"Try another food or try again in a moment."
            )
        _set_cache_value(cache_key, result)
        return result

    except Exception:
        if food_name in LOCAL_CALORIE_ESTIMATES:
            _set_last_provider("calorie", "local_estimates")
            result = (
                f"I could not reach calorie providers right now. "
                f"Fallback estimate: {food_name} contains approximately "
                f"{LOCAL_CALORIE_ESTIMATES[food_name]} kcal per 100g."
            )
            _set_cache_value(cache_key, result)
            return result
        result = (
            f"I could not reach calorie providers right now and I do not have a local "
            f"estimate for {food}. Try another food or try again in a moment."
        )
        _set_last_provider("calorie", "none")
        _set_cache_value(cache_key, result)
        return result


@mcp.tool()
def get_recipe(ingredient: str, cuisine: str = "") -> str:
    """Fetch recipe ideas from configured providers."""

    ingredient = _normalize_text(ingredient)
    cuisine = cuisine.strip()
    if not ingredient:
        return "Please provide an ingredient, for example: chicken, egg, or rice."

    cache_key = f"recipe:{ingredient}|{cuisine.lower()}"
    cached = _get_cache_value(cache_key)
    if cached:
        return cached

    try:
        providers = []
        if RECIPE_PROVIDER == "spoonacular":
            providers = ["spoonacular", "themealdb"]
        elif RECIPE_PROVIDER == "themealdb":
            providers = ["themealdb", "spoonacular"]
        else:
            providers = ["spoonacular", "themealdb"]

        result = None
        for provider in providers:
            if provider == "spoonacular":
                result = _fetch_recipe_from_spoonacular(ingredient)
            elif provider == "themealdb":
                result = _fetch_recipe_from_themealdb(ingredient, cuisine)
            if result:
                _set_cache_value(cache_key, result)
                return result

        result = (
            f"I could not find recipe ideas for {ingredient} right now. "
            f"Try another ingredient like chicken, egg, rice, pasta, or tomato."
        )
        _set_last_provider("recipe", "none")
        _set_cache_value(cache_key, result)
        return result

    except Exception:
        result = (
            f"I could not reach recipe providers right now. "
            f"Try common ingredients like chicken, egg, rice, pasta, or tomato."
        )
        _set_last_provider("recipe", "none")
        _set_cache_value(cache_key, result)
        return result


@mcp.tool()
def manage_recipe_steps(action: str = "next") -> str:
    """
    Manage current recipe steps.
    Actions: status, next, repeat, reset.
    """
    normalized_action = _normalize_text(action)

    if normalized_action == "reset":
        _clear_recipe_state()
        return "Recipe step tracker reset."

    with recipe_state_lock:
        recipe_name = recipe_state["recipe_name"]
        steps = list(recipe_state["steps"])
        step_index = int(recipe_state["step_index"])
        provider = recipe_state["provider"]

        if not steps:
            return (
                "I do not have step-by-step instructions loaded yet. "
                "Ask me about a specific recipe name first."
            )

        total = len(steps)

        if normalized_action == "status":
            if step_index < 0:
                return (
                    f"Loaded {recipe_name} from {provider}. "
                    f"Say 'next step' to begin ({total} steps total)."
                )
            return f"{recipe_name}: currently at step {step_index + 1} of {total}."

        if normalized_action == "repeat":
            if step_index < 0:
                return f"{recipe_name}: say 'next step' to begin."
            return f"Step {step_index + 1}/{total}: {steps[step_index]}"

        if normalized_action == "next":
            next_index = step_index + 1
            if next_index >= total:
                return (
                    f"You have completed all {total} steps for {recipe_name}. "
                    "Say 'repeat' to hear the last step or 'reset' to start over."
                )
            recipe_state["step_index"] = next_index
            return f"Step {next_index + 1}/{total}: {steps[next_index]}"

        return "Invalid action. Use status, next, repeat, or reset."


@mcp.tool()
def manage_steps(action: str, value: int = 0) -> str:
    """Manage step count. action can be add, get, or reset."""

    action = _normalize_text(action)

    if action == "add":
        steps_to_add = int(value)
        if steps_to_add <= 0:
            return "Please provide a positive number of steps."
        if steps_to_add > 200000:
            return "That step value is too high. Please provide a realistic daily number."

        with steps_lock:
            storage["steps"] += steps_to_add
            total = storage["steps"]
        return f"Added {steps_to_add} steps. Current total: {total} steps."

    if action == "get":
        with steps_lock:
            total = storage["steps"]
        return f"Current step total: {total} steps."

    if action == "reset":
        with steps_lock:
            storage["steps"] = 0
        return "Step count reset to 0."

    return "Invalid action. Use add, get, or reset."


@mcp.tool()
def get_provider_status() -> str:
    """Return current provider configuration and feature toggles."""
    calorie_chain = (
        "usda -> openfoodfacts -> local_estimates"
        if CALORIE_PROVIDER == "auto"
        else (
            "usda -> openfoodfacts -> local_estimates"
            if CALORIE_PROVIDER == "usda"
            else "openfoodfacts -> usda -> local_estimates"
        )
    )
    recipe_chain = (
        "spoonacular -> themealdb"
        if RECIPE_PROVIDER == "auto"
        else (
            "spoonacular -> themealdb"
            if RECIPE_PROVIDER == "spoonacular"
            else "themealdb -> spoonacular"
        )
    )

    return (
        "MCP Health provider status:\n"
        f"- calorie_provider_mode: {CALORIE_PROVIDER}\n"
        f"- calorie_provider_chain: {calorie_chain}\n"
        f"- recipe_provider_mode: {RECIPE_PROVIDER}\n"
        f"- recipe_provider_chain: {recipe_chain}\n"
        f"- usda_api_key_configured: {'yes' if bool(USDA_API_KEY) else 'no'}\n"
        f"- spoonacular_api_key_configured: {'yes' if bool(SPOONACULAR_API_KEY) else 'no'}\n"
        f"- last_calorie_provider_used: {provider_state['last_calorie_provider_used']}\n"
        f"- last_recipe_provider_used: {provider_state['last_recipe_provider_used']}\n"
        f"- recipe_steps_loaded: {len(recipe_state['steps'])}\n"
        f"- recipe_step_position: {recipe_state['step_index'] + 1 if recipe_state['step_index'] >= 0 else 0}\n"
        f"- use_system_proxy: {'yes' if USE_SYSTEM_PROXY else 'no'}\n"
        f"- http_retries: {HTTP_RETRIES}\n"
        f"- cache_ttl_seconds: {CACHE_TTL_SECONDS}"
    )


if __name__ == "__main__":
    try:
        mcp.run()
    except KeyboardInterrupt:
        print("\nHealth MCP server stopped by user.")