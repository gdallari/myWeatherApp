- logic bugs and missing edge cases;
- tests that do not really test the criterion;
- security issues;
- scope creep;
- code that will be hard to maintain;
- for UI changes: controls come from src/components/ui, styling uses theme tokens, browser tests
  in frontend/e2e/ really exercise the UI criteria, and empty, loading and error states are handled.
