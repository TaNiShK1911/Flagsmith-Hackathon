"""Heavy spike test: 100 requests, then trigger agent."""
import asyncio
import httpx

async def main():
    base = "http://localhost:8000"
    async with httpx.AsyncClient(timeout=300) as c:
        # Clear
        await c.post(f"{base}/api/clear-telemetry")
        print("Cleared telemetry")

        # Heavy spike: 100 requests
        r = await c.post(f"{base}/simulate", json={
            "requests_count": 100,
            "identity": "runaway-bot-99",
            "plan": "free",
            "delay_ms": 0,
        })
        print(f"Simulate response status: {r.status_code}")
        if r.status_code != 200:
            print(f"Error: {r.text[:500]}")
            return
        sim = r.json()
        print(f"Simulated {sim['simulated_requests']} requests, total: ${sim['total_cost_usd']:.4f}")

        # Check spend
        r = await c.get(f"{base}/api/spend")
        spend = r.json()
        print(f"Burn rate: ${spend['cost_per_hr_usd']:.2f}/hr")
        print(f"Is spike: {spend['is_spike']}")
        print(f"Segments: {spend['by_segment']}")

        # Trigger agent
        r = await c.post(f"{base}/api/agent/trigger")
        result = r.json()
        if result.get("id"):
            print(f"Proposal created: {result['id']}")
            for t in result.get("tiers", []):
                print(f"  {t['name']}: saves ${t['projected_savings_usd_per_hr']:.2f}/hr")
            print(f"  Culprit: {result.get('culprit')}")
        else:
            print(f"Agent result: {result}")

asyncio.run(main())
