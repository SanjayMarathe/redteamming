"""Production entry point: build the Bureau (Gateway + Recon + Attack) and run.

One process, one public entry point (the Gateway). Set ``GATEWAY_MAILBOX=true``
to register with Agentverse so ASI:One can reach the Gateway. Set
``DEMO_MANDATE`` to also spawn a local test client that fires one mandate on
startup (no ASI:One needed).
"""

from __future__ import annotations

from typing import Optional

from uagents import Bureau

from redteam.agents.attack_worker import make_attack_worker
from redteam.agents.gateway import make_gateway
from redteam.agents.recon_worker import make_recon_worker
from redteam.agents.test_client import ClientState, make_test_client
from redteam.config import Settings


def build_bureau(settings: Settings, demo_mandate: Optional[str] = None):
    """Wire the three agents into a Bureau. Returns (bureau, gateway, recon,
    attack, client_state). ``client_state`` is None unless a demo mandate is set.
    Shared by ``main()`` and the end-to-end test."""
    recon = make_recon_worker(settings)
    attack = make_attack_worker(settings)
    gateway = make_gateway(settings, recon.address, attack.address)

    bureau = Bureau(port=settings.gateway_port)
    bureau.add(gateway)
    bureau.add(recon)
    bureau.add(attack)

    client_state: Optional[ClientState] = None
    if demo_mandate:
        client, client_state = make_test_client(
            gateway.address, demo_mandate, halt_after=settings.demo_halt_after
        )
        bureau.add(client)

    return bureau, gateway, recon, attack, client_state


def main() -> None:
    settings = Settings.load()
    bureau, gateway, recon, attack, _ = build_bureau(
        settings, settings.demo_mandate or None
    )

    print("=" * 70)
    print(" Fetch.ai Red-Teaming Orchestrator")
    print("=" * 70)
    print(f" Gateway (entry point): {gateway.address}")
    print(f" Recon worker:          {recon.address}")
    print(f" Attack worker:         {attack.address}")
    print(f" pyrit-mcp launch:      {settings.pyrit_mcp_cmd} {' '.join(settings.pyrit_mcp_args)}")
    print(f" ASI:One brain:         {'enabled' if settings.asi1_api_key else 'deterministic fallback'}")
    print(f" Mailbox (ASI:One):     {'ON' if settings.gateway_mailbox else 'off (local only)'}")
    if settings.demo_mandate:
        print(f" Demo mandate:          {settings.demo_mandate}")
    print("=" * 70)

    bureau.run()


if __name__ == "__main__":
    main()
