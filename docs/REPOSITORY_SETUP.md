# GitHub repository setup

Remote repository:
- Owner: dikshant-exe
- Repository: self-maintaining-apis
- Description: A vendor-neutral API reliability engine for observing, diagnosing and safely recovering services.
- Visibility: public. Do not commit secrets, customer telemetry or production configuration.

The remote repository now exists. The initial main branch is retained as the scaffold. Project implementation is published on feature/otel-ingestion-console. Review the feature branch and open a pull request to main; do not push experimental work directly to main.

To work locally:
1. Clone https://github.com/dikshant-exe/self-maintaining-apis
2. Check out feature/otel-ingestion-console.
3. Create a Python virtual environment and install dependencies with python -m pip install -e ".[dev]".
4. Run python -m pytest before proposing changes.

Keep real telemetry, access tokens, environment files and infrastructure credentials out of Git. No license has been selected; decide deliberately before declaring an open-source release.
