# LLM Retail Summary Reliability

Thesis project with a React/Vite frontend and FastAPI backend for retail KPI analytics, summary generation, and evaluation.

## Requirements

- Python 3.10+ and Node.js 20+ (Node.js 20.19+ or 22.12+ recommended for current Vite).
- Git.

## Run locally

1. In `backend/`, create and activate a virtual environment, then install dependencies:
   `python -m venv .venv` and `pip install -r requirements.txt`.
2. Copy `backend/.env.example` to `backend/.env`. Keep provider keys private. The default generation mode is `mock`; live providers require a valid key and explicit configuration.
3. Start the API from `backend/`: `python -m uvicorn app.main:app --reload`.
4. In another terminal, run `cd frontend`, `npm ci`, then `npm run dev`. Open the URL printed by Vite.

## Data and models

Research datasets, prepared input bundles, annotations, reference drafts, submissions, and model weights are not included. They must be obtained separately from the project owner under the applicable data terms. The application expects local data under the configured `DATA_DIR` (default `backend/runtime_data/`).

## GPU status

GPU execution depends on the host, CUDA/runtime, model files, and configuration.
Real 3B inference must still be validated on the target GPU. Run the repeatable
offline checks with the backend virtualenv's Python: `python colab/check_local_3b.py`.

The new casebook16 local cohort uses the pinned Ministral 3 3B Instruct 2512
Q4_K_M artifact for B1/B2/B3 and Auto. Follow [the 3B setup](docs/LOCAL_3B.md).
Historical 14B smoke scripts/results remain separate.
