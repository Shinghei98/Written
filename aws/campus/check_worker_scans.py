"""Check two complete ECR Basic responses offline. This cannot publish or deploy."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import argparse
import json
import re


def timestamp(value):
    date = datetime.fromisoformat(value)
    if date.tzinfo is None:
        raise ValueError("Expected a timestamp with time zone")
    return date


def check_scan(response, repository, digest, since):
    if (not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
            or response["repositoryName"] != repository or response["imageId"]["imageDigest"] != digest):
        raise ValueError("Unexpected repository or manifest digest")
    if response["imageScanStatus"]["status"] != "COMPLETE" or response.get("nextToken"):
        raise ValueError("Scan incomplete or paginated")
    details = response["imageScanFindings"]
    if timestamp(details["imageScanCompletedAt"]) < timestamp(since):
        raise ValueError("Scan predates the requested review")
    timestamp(details["vulnerabilitySourceUpdatedAt"])
    counts = details["findingSeverityCounts"]
    findings = details["findings"]
    if (not isinstance(counts, dict) or not isinstance(findings, list) or details.get("enhancedFindings")
            or any(type(count) is not int or count < 0 for count in counts.values())):
        raise ValueError("Expected complete ECR Basic findings")
    actual = Counter(f["severity"] for f in findings)
    if actual != Counter(counts):
        raise ValueError("Finding counts do not match the reported findings")
    if set(actual) - {"INFORMATIONAL", "LOW", "MEDIUM"}:
        raise ValueError("Critical, high or unclassified findings require review")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True, help="Review start time in ISO 8601 with zone")
    for lane in ("profile", "stickers"):
        parser.add_argument(lane, type=Path, help=f"{lane} describe-image-scan-findings JSON")
    args = parser.parse_args()
    reviewed = json.loads(Path(__file__).with_name("minimal-verified.json").read_text())["scans"]
    results = {}
    for lane in ("profile", "stickers"):
        row = json.loads(getattr(args, lane).read_text())
        results[lane] = check_scan(row, "written-campus-pilot/" + lane, reviewed[lane]["digest"], args.since)
    print(json.dumps(results, sort_keys=True))


if __name__ == "__main__":
    main()
