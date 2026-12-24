"""Compatibility imports for the catalogue's source adapters."""
from jobradar import local
from jobradar.core import queries

from job_catalog.campus import CAMPUS_BOARDS, campus_jobs, campus_url
from job_catalog.discovery import discover_jobs, opencli_batch
from job_catalog.geography import campus_city, city_aliases, domestic_names, jobspy_city, locations
from job_catalog.jobspy import jobspy_search, linkedin_batch
from job_catalog.model import GROUPS, Job, category, job_kind
from job_catalog.opencli import boss_batch, frontpage_job, opencli, opencli_data
from job_catalog.radar import PAY_LINE, radar_jobs, stated_pay
from job_catalog.runtime import BIN, DAY, NOW, ROOT, run_tool

__all__ = [
    "BIN", "CAMPUS_BOARDS", "DAY", "GROUPS", "Job", "NOW", "PAY_LINE", "ROOT",
    "boss_batch", "campus_city", "campus_jobs", "campus_url", "category", "city_aliases",
    "discover_jobs", "domestic_names", "frontpage_job", "job_kind", "jobspy_city",
    "jobspy_search", "linkedin_batch", "local", "locations", "opencli", "opencli_batch",
    "opencli_data", "queries", "radar_jobs", "run_tool", "stated_pay",
]
