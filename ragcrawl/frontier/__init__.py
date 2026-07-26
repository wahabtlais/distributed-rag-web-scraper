"""URL admission control: canonicalization, robots.txt, politeness, breaker.

Imported only by ``ragcrawl.tasks``, ``ragcrawl.api``, or ``ragcrawl.cli``
(IMPLEMENTATION_PLAN.md §3.3) — never performs HTTP requests to targets
itself (that's ``fetcher/``).
"""
