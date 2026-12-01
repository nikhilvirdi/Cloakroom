"""Entry point for `python -m cloakroom.gateway.cloakd` (the daemon)."""

from cloakroom.gateway.daemon import main

if __name__ == "__main__":
    raise SystemExit(main())
