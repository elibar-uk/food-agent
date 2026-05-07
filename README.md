# Health Food Agent

A multi-agent health assistant built with Google ADK and an MCP tool server.

The project routes user requests to specialist agents for:
- calorie and nutrition lookup
- recipe suggestions
- step tracking

## Repository functionality

### 1) Root orchestrator agent
- File: `health_food_agent/agent.py`
- Agent name: `health_root_agent`
- Responsibility: routes user intent to specialist sub-agents
- Delegation: `calorie_agent`, `recipe_agent`, and `step_agent` handle domain-specific tool calls
- Supports mixed requests (for example, steps + recipe in one prompt)

### 2) Calorie agent
- File: `health_food_agent/calorie_agent/agent.py`
- Tool used: `get_calories`
- Data sources: USDA FoodData Central (primary) and Open Food Facts (fallback)
- Behavior: fetches calories per 100g with local estimate fallback when providers are unavailable

### 3) Recipe agent
- File: `health_food_agent/recipe_agent/agent.py`
- Tools used: `get_recipe`, `manage_recipe_steps`
- Data sources: Spoonacular (primary) and TheMealDB (fallback)
- Behavior:
  - returns recipe ideas based on ingredient (and optional cuisine fallback)
  - supports step-by-step cooking flow (`next`, `repeat`, `status`, `reset`)

### 4) Step agent
- File: `health_food_agent/step_agent/agent.py`
- Tool used: `manage_steps`
- Behavior:
  - add steps
  - get current total
  - reset total
- Note: step state is currently in-memory and resets when the MCP server restarts

### 5) MCP tool server
- File: `health_food_agent/mcp_server/mcp_health_server.py`
- Exposes tools:
  - `get_calories(food: str)`
  - `get_recipe(ingredient: str, cuisine: str = "")`
  - `manage_recipe_steps(action: str = "next")`
  - `manage_steps(action: str, value: int = 0)`
  - `get_provider_status()`
- Provider fallback:
  - Calories: USDA FoodData Central -> Open Food Facts -> local estimates
  - Recipes: Spoonacular -> TheMealDB
- Reliability features:
  - incremental retries with jitter
  - in-memory response cache (TTL)
  - optional proxy bypass (`HEALTH_USE_SYSTEM_PROXY=false`)
  - graceful shutdown on `Ctrl+C`

## Prerequisites

- Python 3.10+ (3.11 recommended)
- Internet access (required for Open Food Facts and TheMealDB API calls)
- Google ADK-compatible environment and credentials for your chosen model

## Install

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install google-adk mcp requests python-dotenv
```

## Gemini API key setup

The ADK agents in this project use Gemini (`gemini-2.0-flash` by default), so you must provide a Google API key.

1) Create your local env file from the example:

```bash
cp .env.example .env
```

2) Edit `.env` and set your key:

```bash
GOOGLE_API_KEY="your_api_key_here"
HEALTH_AGENT_MODEL="gemini-2.0-flash"
HEALTH_AGENT_MODELS="gemini-2.0-flash,gemini-1.5-flash"
HEALTH_USE_SYSTEM_PROXY="false"
HEALTH_CALORIE_PROVIDER="auto"
HEALTH_RECIPE_PROVIDER="auto"
USDA_API_KEY="your_usda_api_key_here"
SPOONACULAR_API_KEY="your_spoonacular_api_key_here"
```

You can create a key at [Google AI Studio](https://ai.google.dev/gemini-api/docs/api-key).

This project loads `.env` automatically using `python-dotenv`.

If you see temporary `503 UNAVAILABLE` model-capacity errors, switch `HEALTH_AGENT_MODEL`
to another available Gemini model in your account, then restart `adk web`.

You can also set `HEALTH_AGENT_MODELS` as an ordered fallback list. On startup, the app
checks models in order and picks the first available one.

Model fallback behavior:
- model selection is centralized in `health_food_agent/model_config.py`
- `HEALTH_AGENT_MODELS` is evaluated left-to-right (priority order)
- if one model fails with temporary capacity/quota-type errors, the next candidate is tried
- if all configured models fail, startup raises a clear error

If you see `429 RESOURCE_EXHAUSTED` / `quota exceeded`, this is a billing or quota limit.
Model fallback only helps if at least one configured model still has quota.

Quick checks:
- verify your `GOOGLE_API_KEY` is from the intended project
- confirm quota/billing in [Gemini API rate limits](https://ai.google.dev/gemini-api/docs/rate-limits)
- monitor current usage at [Google AI rate limit dashboard](https://ai.dev/rate-limit)
- wait for the retry window shown in the error (for per-minute limits)

If calorie API calls fail with proxy tunnel `403 Forbidden`, set:
- `HEALTH_USE_SYSTEM_PROXY=false` to bypass `HTTP_PROXY/HTTPS_PROXY` in MCP HTTP requests
- restart ADK after changing `.env`

Provider configuration:
- `HEALTH_CALORIE_PROVIDER=auto|usda|openfoodfacts`
- `HEALTH_RECIPE_PROVIDER=auto|spoonacular|themealdb`
- `auto` tries the more reliable provider first, then falls back

MCP reliability configuration:
- `HEALTH_HTTP_RETRIES` (default `3`)
- `HEALTH_HTTP_BACKOFF_SECONDS` (default `1`)
- `HEALTH_HTTP_BACKOFF_JITTER_SECONDS` (default `0.35`)
- `HEALTH_CACHE_TTL_SECONDS` (default `600`)

## Run

### Option A: Run the MCP server directly (tool testing)

```bash
python health_food_agent/mcp_server/mcp_health_server.py
```

This starts the MCP server that provides calories, recipe, and steps tools.

### Option B: Run the ADK agent app

From the repository root:

```bash
adk web
```

Then select/load the `health_food_agent` agent package in the ADK UI.

If you prefer CLI execution and your ADK version supports it, use:

```bash
adk run health_food_agent
```

## Example prompts

- "How many calories are in paneer?"
- "What can I cook with chicken and rice?"
- "I walked 5000 steps"
- "How many steps have I done today?"
- "I walked 8000 steps and have eggs, what should I eat?"

Recipe-focused prompts:
- "Give me omelet recipe ideas."
- "What can I cook with paneer and tomato?"
- "Provencal Omelette Cake"
- "What is Provencal Omelette Cake?"
- "Next step"
- "Repeat step"
- "Recipe status"
- "Reset recipe steps"
- "Call get_provider_status and return the full output."

## Notes

- The model is configured through `HEALTH_AGENT_MODEL` in `.env`.
- For automatic failover, set `HEALTH_AGENT_MODELS` (comma-separated priority list).
- Default model is `gemini-2.0-flash`.
