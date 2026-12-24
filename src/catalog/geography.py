"""Interpret the locations supplied by each provider."""
import csv
import json
import re
from functools import lru_cache
from importlib.metadata import distribution


@lru_cache
def domestic_names():
    names = set("全国 中国 中国大陆 内地 大陆 北京 上海 重庆 天津 广西 西藏 宁夏 内蒙古 新疆 香港".split())
    with distribution("cpca").locate_file("cpca/resources/adcodes.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if row["adcode"][:2] not in {"71", "81", "82"}:
                name = row["name"]
                names.update((name, re.sub(r"(省|市|地区|盟)$", "", name)))
    return names


@lru_cache(maxsize=16000)
def locations(raw):
    cities = json.loads(raw)
    found = [s for s in cities if s in domestic_names() or s in ("中国香港", "Hong Kong")]
    return "、".join(found)


def jobspy_city(raw, region):
    city = str(raw or "").strip()
    hong_kong = re.search(r"hong\s*kong|香港|(?:^|,\s*)hk$", city, re.I)
    if region == "HK":
        if hong_kong:
            return city if "香港" in city else f"香港 · {city}"
        return ""
    if hong_kong or re.search(r"taiwan|maca[ou]|澳门|澳門|臺灣|台湾", city, re.I):
        return ""
    if not re.search(r"\bchina\b|中国|中國", city, re.I) and city.split(",")[0] not in domestic_names():
        return ""
    translations = {"shenzhen":"深圳", "dongguan":"东莞", "guangzhou":"广州", "shanghai":"上海",
                    "beijing":"北京", "hangzhou":"杭州", "chengdu":"成都", "suzhou":"苏州", "wuhan":"武汉",
                    "nanjing":"南京", "xiamen":"厦门", "zhuhai":"珠海", "foshan":"佛山", "tianjin":"天津"}
    first = city.split(",")[0].strip()
    return translations.get(first.casefold(), city)


@lru_cache
def city_aliases():
    # District names can refer to more than one city, e.g. 鼓楼区.
    with distribution("cpca").locate_file("cpca/resources/adcodes.csv").open(encoding="utf-8-sig") as f:
        areas = {r["adcode"][:6]: r["name"] for r in csv.DictReader(f)}
    cities, districts = {}, {}
    for code, name in areas.items():
        if code[:2] in ("71","81","82"):
            continue
        if code.endswith("0000") and code[:2] in ("11","12","31","50"):
            cities[name] = name.removesuffix("市")
        elif code.endswith("00") and not code.endswith("0000") and name not in ("市辖区","县") and "直辖" not in name:
            cities[name] = name.removesuffix("市")
    for code, name in areas.items():
        if code.endswith("00"):
            continue
        parent = areas.get(code[:4] + "00")
        city = cities.get(parent) or cities.get(areas.get(code[:2] + "0000"))
        if city:
            districts.setdefault(name, set()).add(city)
        elif name.endswith("市") and code[:2] not in ("71","81","82"):
            cities[name] = name[:-1]
    return {**cities, **{c:c for c in cities.values()}}, districts


def campus_city(location, area):
    cities, districts = city_aliases()
    parts = re.split(r"[·\s|\-]+", location.strip())
    name = parts[0]
    city = cities.get(name)
    if not city:
        options = districts.get(name, set())
        if len(options) == 1:
            city = next(iter(options))
        elif area == "深圳" and area in options:
            city = area
        elif name == "全国":
            city = name
    return city if area == "全国" or city == area else None
