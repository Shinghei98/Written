# Independent review of inference changes

For each change to Written’s experimental extraction, retrieval, inference, review or ambiguity-card behavior in this directory, ask an independent agent to review the change for overfitting. Reuse the reviewer for revisions when available. Keep the review local and synthetic unless the user separately authorizes other data or services.

- Identify what should remain true across people, sources and topics. Check whether the implementation depends on a specific project, exact record numbers, labels, benchmark contents or answer keys.
- Challenge the rule with an unrelated positive case and a close negative case. When relevant, vary ordering, names, formatting, contradictory evidence and duplicates. Check both useful discoveries lost and unsupported suggestions retained.
- Report concrete failures to the implementer. Recheck any changes and rerun the frozen baseline. A case that informed a fix is a development example.
- Distinguish mechanical checks from semantic quality and owner confirmation. Report limitations and any unavailable review explicitly.

Keep private evidence and responses outside Git. This review does not authorize deployment or access to pilot data.
