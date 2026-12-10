# Testing and evaluation rules

- Prefer a failing focused test before implementation.
- Unit tests must not require Ollama, PostgreSQL, or Langfuse credentials.
- Mark service-dependent tests with the repository's pytest markers.
- Evaluate behavior and result semantics, not exact SQL formatting.
- Treat failed queries and empty results as distinct outcomes.
- Never use invented rows to make a failed query appear successful.
