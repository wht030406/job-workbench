"""Canonical job records, stable source identifiers and role classification."""
import hashlib
import re
from dataclasses import asdict, dataclass


@dataclass
class Job:
    region: str
    source: str
    ref: str
    title: str
    company: str
    city: str
    category: str
    kind: str
    url: str
    posted: str = ""
    deadline: str = ""
    observed: str = ""
    degree: str = ""
    graduation: str = ""
    low: float | None = None
    high: float | None = None
    currency: str = ""
    period: str = ""
    description: str = ""

    def record(self):
        key = self.source + "|" + self.ref
        code = self.region + "-" + hashlib.sha256(key.encode()).hexdigest()[:14].upper()
        return code, asdict(self)


GROUPS = {
    "软件与数据": r"software|developer|cyber|data |information technology|programmer|算法|软件|数据|后端|前端|运维",
    "工程研发": r"engineer|electri|mechanic|research|工程师|研发|机械|电气",
    "制造与质量": r"manufactur|quality|production|工艺|质量|生产|设备",
    "金融与咨询": r"bank|financ|account|audit|advisory|consultan|investment|财务|审计|投资|银行|咨询",
    "产品与运营": r"product|operation|project manag|产品|运营|项目管理",
    "市场与销售": r"marketing|sales|retail|business development|市场|销售|零售",
    "职能与管培": r"trainee|human resource|admin|legal|secretar|人力|管培|行政|法务",
    "教育与医疗": r"teach|nurs|medical|clinic|education|教师|医药|临床",
    "设计": r"design|设计",
}


def category(title, upstream=""):
    for group, pattern in GROUPS.items():
        if re.search(pattern, title, re.I):
            return group
    return {"技术":"软件与数据", "工程制造":"制造与质量", "金融":"金融与咨询", "职能":"职能与管培",
            "管培":"职能与管培", "产品":"产品与运营", "运营":"产品与运营", "市场销售":"市场与销售",
            "门店零售":"市场与销售", "医药":"教育与医疗", "设计":"设计"}.get(upstream, upstream or "其他")


def job_kind(title, raw_type=""):
    if re.search(r"\bintern(?:ship)?\b|實習|实习", title, re.I) or "intern" in raw_type.lower():
        return "实习"
    if re.search(r"\bgraduate\b|management trainee|應屆|应届|校招|管培", title, re.I):
        return "校招"
    return "社招" if raw_type else "类型待核"
