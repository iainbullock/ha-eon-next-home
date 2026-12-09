"""Print what E.ON currently reports about the EV's battery (read-only).

Usage: python scripts/probe/probe_ev_charge.py   (with EON_API_KEY set)

For each EV: the state of charge, when it was read, the car's charge limit and
the smart-control state. Run it while the car is idle, then twice during a
charge about 30 minutes apart, to see whether the reading moves while charging.
Account numbers and device IDs are redacted, and nothing is written to disk.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from probe_common import errors_summary, gql, mark_sensitive, scrub_text  # noqa: E402

# The same fields the integration reads (_EV_DEVICE_FIELDS in const.py)
QUERY = """
query ProbeEVCharge($accountNumber: String!) {
  devices(accountNumber: $accountNumber) {
    id
    deviceType
    status {
      current currentState isSuspended
      ... on SmartFlexVehicleStatus { stateOfCharge { value timestamp } stateOfChargeLimit { upperSocLimit } }
      ... on SmartFlexChargePointStatus { stateOfCharge { value timestamp } stateOfChargeLimit { upperSocLimit } }
    }
    ... on SmartFlexVehicle { make model }
  }
}
"""


def age(timestamp: str | None, now: datetime) -> str:
    try:
        read = datetime.fromisoformat((timestamp or "").replace("Z", "+00:00"))
        minutes = int((now - read).total_seconds() // 60)
    except (TypeError, ValueError):
        return "unknown"
    return f"{minutes // 60}h {minutes % 60}m"


def show(device: dict, now: datetime) -> None:
    status = device.get("status") or {}
    charge = status.get("stateOfCharge") or {}
    limit = status.get("stateOfChargeLimit") or {}
    rows = {
        "device type": device.get("deviceType"),
        "make / model": f"{device.get('make')} {device.get('model')}",
        "state of charge": charge.get("value"),
        "reading timestamp": charge.get("timestamp"),
        "reading age": age(charge.get("timestamp"), now),
        "car charge limit": limit.get("upperSocLimit"),
        "current": status.get("current"),
        "smart-control state": status.get("currentState"),
        "suspended": status.get("isSuspended"),
    }
    for label, value in rows.items():
        print(scrub_text(f"  {label:<20} {json.dumps(value)}"))


def main() -> None:
    body = gql("query { viewer { accounts { number } } }")
    accounts = ((body.get("data") or {}).get("viewer") or {}).get("accounts") or []
    if not accounts:
        sys.exit(scrub_text(f"No accounts visible: {errors_summary(body)}"))
    numbers = [a["number"] for a in accounts]
    for number in numbers:
        mark_sensitive(number, "<ACCOUNT_NUMBER>")

    now = datetime.now(timezone.utc)
    print(f"Run at {now.isoformat(timespec='seconds')}")
    for index, number in enumerate(numbers, 1):
        body = gql(QUERY, {"accountNumber": number})
        devices = (body.get("data") or {}).get("devices") or []
        for device in devices:
            mark_sensitive(device.get("id"), "<DEVICE_ID>")
        if body.get("errors"):
            print(scrub_text(f"Account {index} errors: {errors_summary(body)}"))
        if not devices:
            print(f"Account {index}: no devices")
        for device in devices:
            print(f"Account {index} device:")
            show(device, now)


if __name__ == "__main__":
    main()
