# /tdd

Implement one bounded behavior test-first:

1. Identify the smallest vertical slice and acceptance criterion.
2. Add a focused failing test without implementation code.
3. Confirm it fails for the expected reason.
4. Implement the smallest change that makes it pass.
5. Run `make check-fast` and the relevant evaluation.

Do not refactor while the focused test is red.
