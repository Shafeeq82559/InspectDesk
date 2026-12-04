"""Build prompts for the summary model.

Each prompt has three parts: fixed instructions, a JSON <data> block with the
structured facts, and the task. Keeping facts in JSON stops the model from
mixing up rooms and severities.
"""

from __future__ import annotations

import json

from .models import Finding, Inspection, Property

SYSTEM_INSTRUCTIONS = """You write the summary section of a building inspection report.
Rules:
- Write for a property owner with no building knowledge.
- Mention every critical and major finding by room.
- Do not invent findings that are not in the data.
- Do not give prices or name contractors.
- Use plain sentences, no lists or headings."""

SECTION_TASKS = {
    "summary": "Write the summary of the inspection.",
    "next_steps": "Write the recommended next steps, most urgent first.",
    "urgent_notice": "Write a short notice explaining why the report is urgent.",
}


def finding_facts(findings: list[Finding]) -> list[dict]:
    return [
        {
            "room": f.room,
            "category": f.category,
            "severity": f.severity.value,
            "description": f.description,
        }
        for f in sorted(findings, key=lambda f: (-f.severity.rank, f.room, f.id or 0))
    ]


def build_data(prop: Property, inspection: Inspection, findings: list[Finding]) -> dict:
    return {
        "address": prop.address,
        "postcode": prop.postcode,
        "property_type": prop.property_type.value,
        "floor_area_sqm": prop.floor_area_sqm,
        "year_built": prop.year_built,
        "inspection_date": inspection.starts_at.date().isoformat(),
        "findings": finding_facts(findings),
    }


def build_prompt(section: str, prop: Property, inspection: Inspection, findings: list[Finding], word_limit: int | None = None) -> str:
    if section not in SECTION_TASKS:
        raise ValueError(f"Unknown prompt section '{section}'")
    data = build_data(prop, inspection, findings)
    task = SECTION_TASKS[section]
    if word_limit:
        task += f" Use at most {word_limit} words."
    return "\n\n".join(
        [
            SYSTEM_INSTRUCTIONS,
            "<data>\n" + json.dumps(data, indent=2, sort_keys=True) + "\n</data>",
            "Task: " + task,
        ]
    )


def estimate_prompt_size(prompt: str) -> int:
    """Rough token estimate (4 characters per token)."""
    return max(1, len(prompt) // 4)
