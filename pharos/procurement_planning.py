"""Run advanced procurement planning from local JSON without network or model calls."""
import argparse
from datetime import date
import json
from pathlib import Path

from .lead_time_forecast import Request, backtest, forecast
from .schedule_leveling import LevelingRequest, level_resources
from .schedule_network import Calendar, NetworkRequest, assess_network
from .schedule_project_xml import import_project_xml
from .schedule_primavera_xer import XERCalendarReview, import_primavera_xer, review_reference


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", choices=("network", "level-resources", "project-xml", "primavera-xer", "xer-review-info", "forecast", "backtest"))
    parser.add_argument("input", type=Path)
    parser.add_argument("--test-from", type=date.fromisoformat)
    parser.add_argument("--reviewed-calendar", type=Path)
    parser.add_argument("--xer-encoding", choices=("utf-8-sig", "cp1252"), default="utf-8-sig")
    args = parser.parse_args(argv)
    try:
        raw = args.input.read_bytes()
        if args.tool == "network":
            result = assess_network(NetworkRequest.model_validate_json(raw))
        elif args.tool == "level-resources":
            result = level_resources(LevelingRequest.model_validate_json(raw))
        elif args.tool == "project-xml":
            if args.reviewed_calendar is None:
                parser.error("project-xml requires --reviewed-calendar calendar.json")
            calendar = Calendar.model_validate_json(args.reviewed_calendar.read_bytes())
            result = assess_network(import_project_xml(raw, args.input.name, calendar))
            result["limitations"].append("Task logic and whole-day durations were imported; the supplied calendar is an explicit planner input, not the original XML calendar.")
        elif args.tool == "xer-review-info":
            result = review_reference(raw, encoding=args.xer_encoding)
        elif args.tool == "primavera-xer":
            if args.reviewed_calendar is None:
                parser.error("primavera-xer requires --reviewed-calendar reviewed-xer-calendar.json")
            review = XERCalendarReview.model_validate_json(args.reviewed_calendar.read_bytes())
            imported = import_primavera_xer(raw, args.input.name, review, encoding=args.xer_encoding)
            result = assess_network(imported.request)
            result["import_provenance"] = imported.provenance
            result["limitations"].append("This is a whole-day recalculation from P6 task logic and the separately reviewed calendar, not a native P6 schedule or round-trip.")
        else:
            request = Request.model_validate_json(raw)
            if args.tool == "backtest":
                if args.test_from is None:
                    parser.error("backtest requires --test-from YYYY-MM-DD")
                result = backtest(request, args.test_from)
            else:
                result = forecast(request)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
