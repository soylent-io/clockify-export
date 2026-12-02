#!/usr/bin/env python3
"""Convert a Clockify JSON export (API dump) to the CSVs of solidtime's Clockify importers.

Usage: clockify2solidtime.py export.json --timezone Europe/Berlin [--out-dir DIR]

Writes projects.csv ("Clockify Projects" importer) and time-entries.csv ("Clockify Time
Entries" importer). Import projects first. --timezone must equal the timezone in the
profile of the solidtime user who runs the import: solidtime reads the CSV times in it.

The importers drop Clockify's per-entry hourly rates, so it also writes rates.csv (rate
per billable entry, applied after the import by solidtime-apply-rates.php) and
member-rates.csv (each user's latest rate, to set as member rate in solidtime).
project-members.csv lists Clockify's project memberships, for
solidtime-sync-project-members.php.
"""
import argparse
import collections
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_HEADER = ["Project", "Client", "Status", "Visibility", "Billability", "Tasks", "Estimated (h)"]
ENTRY_HEADER = ["Project", "Client", "Description", "Task", "User", "Email", "Tags", "Billable",
                "Type", "Start Date", "Start Time", "End Date", "End Time"]
RATE_HEADER = ["Email", "Start (UTC)", "End (UTC)", "Billable Rate (cents)"]
PROJECT_MEMBER_HEADER = ["Email", "User", "Project", "Client"]
MEMBER_RATE_HEADER = ["Email", "User", "Latest Billable Rate", "Currency", "Last Entry"]


def warn(msg):
    print(f"warning: {msg}", file=sys.stderr)


def date_time(iso_utc, tz):
    """'2026-10-31T21:00:00Z' -> ('10/31/2026', '09:00:00 PM') in tz."""
    local = datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(tz)
    return local.strftime("%m/%d/%Y"), local.strftime("%I:%M:%S %p")


def utc(iso):
    """Normalizes to 'YYYY-MM-DD HH:MM:SS' in UTC, as solidtime stores it."""
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def check_list_item(kind, name):
    # The importers split task and tag lists on ", ".
    if ", " in name:
        warn(f'{kind} name contains ", " and will be split on import: {name!r}')


def convert(data, tz):
    clients = {c["id"]: c["name"] for c in data.get("clients", [])}
    users = {u["id"]: u for u in data.get("users", [])}
    tags = {t["id"]: t["name"] for t in data.get("tags", [])}
    tasks = {t["id"]: t for t in data.get("tasks", [])}
    projects = {}
    for p in data.get("projects", []):
        client = clients.get(p.get("clientId")) or (p.get("client") or {}).get("name") or ""
        projects[p["id"]] = (p, client)

    tasks_by_project = collections.defaultdict(list)
    for t in tasks.values():
        check_list_item("task", t["name"])
        tasks_by_project[t["projectId"]].append(t["name"])

    project_rows = []
    for pid, (p, client) in projects.items():
        project_rows.append({
            "Project": p["name"],
            "Client": client,
            "Status": "Archived" if p.get("archived") else "Active",
            "Visibility": "Public" if p.get("public") else "Private",
            "Billability": "Yes" if p.get("billable") else "No",
            "Tasks": ", ".join(sorted(tasks_by_project.get(pid, []))),
            "Estimated (h)": "",
        })

    entry_rows = []
    rate_rows = []
    latest_rate = {}  # email -> (start, user name, rate, currency)
    stats = collections.Counter()
    for e in data.get("timeEntries", []):
        interval = e["timeInterval"]
        if not interval.get("end"):
            stats["running entries skipped"] += 1
            continue
        user = users.get(e["userId"])
        if user is None:
            stats["entries of unknown users skipped"] += 1
            continue
        project, client = projects.get(e.get("projectId"), (None, ""))
        if e.get("projectId") and project is None:
            stats["entries with unknown project (imported without project)"] += 1
        task = tasks.get(e.get("taskId"))
        if task is not None and project is not None and task["projectId"] != project["id"]:
            stats["entries whose task belongs to another project (task dropped)"] += 1
            task = None
        tag_names = [tags[t] for t in e.get("tagIds") or [] if t in tags]
        if len(tag_names) < len(e.get("tagIds") or []):
            stats["entries with tags missing from the export (tags dropped)"] += 1
        for name in tag_names:
            check_list_item("tag", name)
        kind = (e.get("type") or "REGULAR").upper()
        if kind not in ("REGULAR", "BREAK"):
            stats[f"{kind} entries imported as regular time"] += 1
        rate = e.get("hourlyRate") or {}
        email = user["email"].lower()
        if e.get("billable") and kind != "BREAK" and rate.get("amount"):
            rate_rows.append({
                "Email": email,
                "Start (UTC)": utc(interval["start"]),
                "End (UTC)": utc(interval["end"]),
                "Billable Rate (cents)": rate["amount"],
            })
            prev = latest_rate.get(email)
            if prev is None or interval["start"] > prev[0]:
                latest_rate[email] = (interval["start"], user.get("name") or email, rate["amount"], rate.get("currency", ""))
        start_date, start_time = date_time(interval["start"], tz)
        end_date, end_time = date_time(interval["end"], tz)
        entry_rows.append({
            "Project": project["name"] if project else "",
            "Client": client,
            "Description": e.get("description") or "",
            "Task": task["name"] if task else "",
            "User": user.get("name") or user["email"],
            "Email": email,
            "Tags": ", ".join(tag_names),
            "Billable": "Yes" if e.get("billable") else "No",
            "Type": "Break" if kind == "BREAK" else "Regular",
            "Start Date": start_date,
            "Start Time": start_time,
            "End Date": end_date,
            "End Time": end_time,
        })
    member_rate_rows = [
        {"Email": email, "User": name, "Latest Billable Rate": f"{amount / 100:.2f}", "Currency": currency, "Last Entry": start[:10]}
        for email, (start, name, amount, currency) in sorted(latest_rate.items())
    ]
    project_member_rows = []
    for p, client in projects.values():
        for m in p.get("memberships") or []:
            user = users.get(m["userId"])
            if user is None or m.get("membershipStatus", "ACTIVE") != "ACTIVE":
                stats["project memberships of unknown or inactive users skipped"] += 1
                continue
            project_member_rows.append({"Email": user["email"].lower(), "User": user.get("name") or user["email"],
                                        "Project": p["name"], "Client": client})
    return project_rows, entry_rows, rate_rows, member_rate_rows, project_member_rows, stats


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("export", type=Path, help="Clockify export.json")
    parser.add_argument("--timezone", required=True, help="IANA timezone of the importing solidtime user")
    parser.add_argument("--out-dir", type=Path, default=Path("."))
    args = parser.parse_args()

    data = json.loads(args.export.read_text(encoding="utf-8"))
    project_rows, entry_rows, rate_rows, member_rate_rows, project_member_rows, stats = convert(data, ZoneInfo(args.timezone))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "projects.csv", PROJECT_HEADER, project_rows)
    write_csv(args.out_dir / "time-entries.csv", ENTRY_HEADER, entry_rows)
    write_csv(args.out_dir / "rates.csv", RATE_HEADER, rate_rows)
    write_csv(args.out_dir / "member-rates.csv", MEMBER_RATE_HEADER, member_rate_rows)
    write_csv(args.out_dir / "project-members.csv", PROJECT_MEMBER_HEADER, project_member_rows)

    print(f"projects.csv: {len(project_rows)} projects; time-entries.csv: {len(entry_rows)} entries; "
          f"rates.csv: {len(rate_rows)} rates; member-rates.csv: {len(member_rate_rows)} members; "
          f"project-members.csv: {len(project_member_rows)} memberships")
    for msg, n in sorted(stats.items()):
        warn(f"{n} {msg}")
    print("Import order in solidtime: Clockify Projects, then Clockify Time Entries. "
          f"The importing user's solidtime timezone must be {args.timezone}.")


if __name__ == "__main__":
    main()
