"""Entry point for `python -m cloakroom.gateway.serve` (the stdio shim)."""

from cloakroom.gateway.shim import main

if __name__ == "__main__":
    raise SystemExit(main())
