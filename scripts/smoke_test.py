#!/usr/bin/env python3
"""Quick smoke test: simulate traffic, check agent triggers, verify proposal."""
import asyncio
import httpx
import sys
import time


async def main():
    base = "http://localhost:8000"
    print("=== TokenThrottle Smoke Test ===\n")

    async with httpx.AsyncClient(timeout=60) as client:
        # 1. Health check
        print("1. Health check...")
        try:
            r = await client.get(f"{base}/api/health")
            print(f"   ✅ {r.json()}")
        except Exception as e:
            print(f"   ❌ Server not running: {e}")
            sys.exit(1)

        # 2. Clear telemetry
        print("2. Clearing telemetry...")
        await client.post(f"{base}/api/clear-telemetry")
        print("   ✅ Cleared")

        # 3. Send a single chat
        print("3. Single chat request...")
        r = await client.post(f"{base}/chat", json={
            "message": "Hello",
            "identity": "test-user",
            "plan": "free",
        })
        data = r.json()
        print(f"   ✅ Model: {data['model_used']}, Cost: ${data['cost_usd']}")

        # 4. Simulate spike
        print("4. Simulating spike (30 requests)...")
        r = await client.post(f"{base}/simulate", json={
            "requests_count": 30,
            "identity": "runaway-bot-99",
            "plan": "free",
            "delay_ms": 20,
        })
        sim = r.json()
        print(f"   ✅ Simulated {sim['simulated_requests']} requests, total: ${sim['total_cost_usd']:.4f}")

        # 5. Check spend
        print("5. Checking spend...")
        r = await client.get(f"{base}/api/spend")
        spend = r.json()
        print(f"   Burn rate: ${spend['cost_per_hr_usd']:.2f}/hr")
        print(f"   Spike: {spend['is_spike']}")

        # 6. Trigger agent
        print("6. Triggering agent...")
        r = await client.post(f"{base}/api/agent/trigger")
        agent_result = r.json()
        if agent_result.get("id"):
            print(f"   ✅ Proposal created: {agent_result['id']}")
            # Show tiers
            for tier in agent_result.get("tiers", []):
                print(f"      {tier['name']}: saves ${tier['projected_savings_usd_per_hr']:.2f}/hr")
        else:
            print(f"   ℹ️ No proposal: {agent_result.get('status', 'no_action')}")

        # 7. Check proposal
        print("7. Latest proposal...")
        r = await client.get(f"{base}/api/proposal/latest")
        proposal = r.json()
        if proposal.get("id"):
            print(f"   ✅ {proposal['id']} ({proposal['status']})")
            print(f"   Culprit: {proposal.get('culprit', {}).get('segment')}")
        else:
            print("   No proposal")

    print("\n=== Smoke test complete ===")


if __name__ == "__main__":
    asyncio.run(main())
