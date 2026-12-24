"""Private CI admission against the approved workflow, charge ceiling and retained billing sources."""
import csv
import io
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING

from .common import Blocked, canonical, decode, digest, fields, identifier, require

JOBS = frozenset(("backend", "ae-cli", "frontend", "deploy-static"))
WORKFLOW = ".github/workflows/ci.yml"
RUNNER = "ubuntu-latest"


def workflow_limits(raw):
    """Accept only the known literal job layout of the approved workflow."""
    entries = raw.decode().split("\njobs:\n")
    require(len(entries) == 2, "wrong-ci-workflow")
    blocks = re.split(r"(?m)^  ([a-zA-Z0-9_-]+):\n", entries[1])
    require(not blocks[0] and len(blocks) == 9 and set(blocks[1::2]) == JOBS, "wrong-ci-workflow")
    start = "    timeout-minutes: ${{ github.event.repository.private && startsWith(" \
            "github.base_ref || github.ref_name, 'ae-private/') && "
    limits = {}
    for name, block in zip(blocks[1::2], blocks[2::2]):
        lines = block.splitlines()
        require(lines[0].startswith(start)
                and re.fullmatch(r"[1-9][0-9]{0,2} \|\| 360 }}", lines[0][len(start):])
                and lines.count("    runs-on: " + RUNNER) == 1
                and not any(line.startswith(("    strategy:", "    uses:")) for line in lines),
                "wrong-ci-workflow")
        limits[name] = int(lines[0][len(start):].split()[0])
    return limits


def validate_budget(value):
    fields(value, "workflow by_job max_microusd additional_microusd")
    digest(value["workflow"])
    limits = fields(value["by_job"], " ".join(JOBS))
    require(all(type(n) is int and 0 < n <= 360 for n in limits.values())
            and type(value["max_microusd"]) is int and value["max_microusd"] > 0
            and type(value["additional_microusd"]) is int and value["additional_microusd"] == 0,
            "unapproved-ci-budget")


def projected(data, index, at):
    fields(data, "owner_id period_start period_end runner included used reserved by_job "
                 "price_microusd paid_overage extra_cost")
    budget = index["budget"]
    validate_budget(budget)
    require(canonical(data["by_job"]) == canonical(budget["by_job"]), "understated-ci-budget")
    require(all(type(data[k]) is int and data[k] >= 0 for k in (
        "owner_id", "period_start", "period_end", "included", "used", "reserved",
        "price_microusd", "extra_cost")), "unverified-free-allowance")
    # PR and post-merge push are distinct natural runs. No reserved retry.
    needed = 2 * sum(budget["by_job"].values()) * data["price_microusd"]
    require(data["owner_id"] == index["owner_id"] and data["runner"] == RUNNER
            and data["period_start"] <= at and data["period_end"] >= index["expires_at"]
            and data["paid_overage"] is False and data["extra_cost"] == 0
            and 0 < needed <= budget["max_microusd"] <= data["included"] - data["used"] - data["reserved"],
            "unverified-free-allowance")


def usage_total(raw, period_start, at):
    """Recompute gross usage from the redacted monthly export, never from net spend."""
    try:
        report = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        require(report.fieldnames == ["date", "product", "sku", "gross_amount"], "wrong-billing-export")
        total = count = 0
        for row in report:
            require(None not in row and row["product"] and row["sku"], "wrong-billing-export")
            date = datetime.strptime(row["date"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            require(period_start <= date.timestamp() <= at
                    and re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,12})?", row["gross_amount"]),
                    "wrong-billing-export")
            # Conservatively include all rows that share this allowance.
            total += int((Decimal(row["gross_amount"]) * 1000000).to_integral_value(rounding=ROUND_CEILING))
            count += 1
        return count, total
    except (csv.Error, UnicodeError, InvalidOperation, ValueError, TypeError):
        raise Blocked("wrong-billing-export") from None


def verify_sources(record, index, load):
    """The grant binds the inspector's index. Each original is a separate private file."""
    data, budget = record["data"], index["budget"]
    projected(data, index, record["at"])
    raw = load("approved-ci.yml", budget["workflow"])
    require(workflow_limits(raw) == budget["by_job"], "wrong-ci-workflow")
    evidence = decode(load("billing-original.json", record["original"]))
    fields(evidence, "scope owner_id inspector reference at through usage_rows sources")
    require(all(evidence[k] == record[k] for k in ("scope", "inspector", "reference", "at"))
            and evidence["owner_id"] == index["owner_id"]
            and type(evidence["through"]) is int and evidence["through"] >= index["expires_at"]
            and type(evidence["usage_rows"]) is int, "wrong-isolation-source")
    sources = fields(evidence["sources"], "usage allowance rate limits reservations")
    require(len({digest(v) for v in sources.values()}) == len(sources), "reused-evidence")
    usage = load("billing-usage.csv", sources["usage"])
    require(usage_total(usage, data["period_start"], record["at"]) == (evidence["usage_rows"], data["used"]),
            "wrong-billing-export")
    # Provider documents are redacted by the independent custodian before
    # sealing. Never try to open a URL, account or path named by the order.
    references = {record["reference"]}

    def original(kind, keys):
        row = decode(load("billing-" + kind + ".json", sources[kind]))
        fields(row, "source kind reference owner_id period_start period_end at capture values")
        expected = "reservation-ledger" if kind == "reservations" else "github.com"
        require(row["source"] == expected and row["kind"] == kind
                and identifier(row["reference"]) not in references
                and type(row["at"]) is int and data["period_start"] <= row["at"] <= record["at"]
                and all(row[k] == data[k] for k in ("owner_id", "period_start", "period_end")),
                "wrong-billing-account")
        references.add(row["reference"])
        # Separate redacted capture, not a digest typed into the projection.
        capture = decode(load("billing-" + kind + ".evidence", digest(row["capture"])))
        fields(capture, "reference owner_id period_start period_end facts")
        require(all(capture[k] == row[k] for k in ("reference", "owner_id", "period_start", "period_end"))
                and canonical(capture["facts"]) == canonical(row["values"]), "wrong-billing-export")
        return fields(row["values"], keys)

    allowance = original("allowance", "included_microusd")
    rate = original("rate", "runner price_microusd")
    limits = original("limits", "effective_since paid_limit_microusd stop_usage storage_overage registry_overage")
    holds = original("reservations", "order scope through amount_microusd other_microusd")
    require(type(allowance["included_microusd"]) is type(rate["price_microusd"]) is int
            and allowance["included_microusd"] == data["included"] and rate["runner"] == RUNNER
            and rate["price_microusd"] == data["price_microusd"]
            and limits["stop_usage"] is True and type(limits["paid_limit_microusd"]) is int
            and limits["paid_limit_microusd"] == 0 and limits["storage_overage"] is False
            and limits["registry_overage"] is False and type(limits["effective_since"]) is int
            and 0 < limits["effective_since"] <= data["period_start"]
            and holds["order"] == index["order"] and holds["scope"] == record["scope"]
            and type(holds["through"]) is int and holds["through"] >= index["expires_at"]
            and type(holds["amount_microusd"]) is type(holds["other_microusd"]) is int
            and holds["amount_microusd"] == budget["max_microusd"] and holds["other_microusd"] == data["reserved"],
            "unverified-free-allowance")
