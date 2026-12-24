"""Normalize custom sections for Resume Matcher."""


def matcher_sections(resume, english=False):
    """Translate shorthand section containers before sending writer output to Matcher."""
    sections = resume.get("customSections") or {}
    metadata = resume.get("sectionMeta") or []
    if not sections and not metadata:
        return resume
    if isinstance(metadata, dict):
        metadata = [dict(value, key=key) for key, value in metadata.items()]
    metadata = [dict(entry) for entry in metadata]
    by_key = {entry["key"]: entry for entry in metadata}
    builtins = [
        ("personalInfo", "personalInfo", "个人信息", "Personal Info"),
        ("summary", "text", "个人简介", "Summary"),
        ("education", "itemList", "教育背景", "Education"),
        ("workExperience", "itemList", "实习与科研经历", "Experience"),
        ("personalProjects", "itemList", "项目经历", "Projects"),
        ("additional", "stringList", "专业技能", "Skills"),
    ]
    # Explicit metadata replaces the upstream template's entire default section list.
    missing = []
    for key, kind, zh, en in builtins:
        if key in by_key:
            by_key[key]["sectionType"] = kind
        elif sections or isinstance(resume.get("sectionMeta"), dict):
            missing.append(dict(id=key, key=key, displayName=en if english else zh,
                                sectionType=kind, isDefault=True, isVisible=True))
    sections = dict(sections)
    for key, section in sections.items():
        if isinstance(section, list):
            items = []
            for entry in section:
                if not isinstance(entry, dict):
                    raise ValueError(f"栏目 {key} 中的条目缺少标题字段")
                item = dict(entry)
                name, role = item.pop("name", ""), item.pop("role", "")
                item["title"] = item.get("title") or name
                labels = dict.fromkeys(v for v in (item.get("subtitle"), name, role) if v and v != item["title"])
                item["subtitle"] = " · ".join(labels)
                items.append(item)
            section = sections[key] = dict(sectionType="itemList", items=items)
        entry = by_key.get(key)
        if entry is None:
            entry = dict(key=key)
            metadata.append(entry)
        entry.setdefault("id", key)
        entry.setdefault("displayName", entry.pop("title", key))
        entry["sectionType"] = section["sectionType"]
        entry.setdefault("isDefault", False)
        entry.setdefault("isVisible", True)
    metadata = missing + metadata
    for i, entry in enumerate(metadata):
        if missing or "order" not in entry:
            entry["order"] = i
    return {**resume, "sectionMeta": metadata, "customSections": sections}
