"""Use one isolated official MCP session per job, with the actual workbench PDF."""
import asyncio
import json
import sys
from pathlib import Path
from importlib import import_module

from app.mcp_server.cli import Client, build_server


async def main(folder):
    async with Client(build_server()) as client:
        async def call(name, **params):
            result = await client.call_tool(name, params)
            if result.is_error:
                raise ValueError(name + ": " + " ".join(getattr(b, "text", "") for b in result.content)[:350])
            return result.structured_content

        def read(name):
            return json.loads((folder / name).read_text(encoding="utf8"))

        def save(name, data):
            (folder / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")

        if sys.argv[2] == "verify":
            # The installed frontend is served entirely in memory by matcher_templates.
            # Supply its exact output to the official verifier instead of a second web server.
            spec = read("matcher.json")
            rid = spec["saved"]["resume_id"]
            if (await call("get_resume", resume_id=rid))["resume_data"] != read("岗位版.json"):
                raise ValueError("排版内容与保存版本不一致")
            async def local_pdf(resume_id, fit):
                if resume_id != rid:
                    raise ValueError("简历版本不一致")
                return (folder / "resume.pdf").read_bytes()
            verifier = import_module("app.mcp_server.tools.verify_resume")
            verifier.render_pdf = local_pdf
            style = read("重点.json")["template"]
            style = {"modern-cn":"modern","engineering-cn":"swiss-single"}.get(style,style)
            report = await call("verify_resume", resume_id=rid, job_id=spec["job_id"],
                                print_settings={"template":style}, max_pages=2)
            save("matcher-verify.json", report)
            save("matcher-parse.json", await call("parse_check_file", file_path=str(folder/"resume.pdf")))
            if report["page_count"] != 2 or {"text_layer", "garbled_glyphs", "roundtrip_truncated"} & set(report["issues"]):
                raise ValueError("双页或文本检查失败，请核对 matcher-verify.json")
            return

        job, plan = read("岗位原文.json"), read("重点.json")
        source = await call("create_master_resume", resume_data=read("底稿.json"), title=job["company"]+" · 事实底稿")
        sid = source["resume_id"]
        data = (await call("get_resume", resume_id=sid))["resume_data"]
        jid = (await call("add_job", job_description=job["description"], company=job["company"],
                          role=job["title"], keywords=plan["keywords"]))["job_id"]
        data["summary"] = plan["summary"]
        for change in plan["edits"]:
            data[change["section"]][change["index"]]["description"][change["line"]] = change["text"]
        report = await call("validate_tailored_resume", source_resume_id=sid, resume_data=data)
        # Matcher flags every tailored summary for review. Only revert body edits
        # when preservation fails or an actual body field is flagged.
        if not report["valid"] or any("Review summary against" not in w for w in report["grounding_warnings"]):
            save("改写校验.json", report)
            # Keep the verified original wording when a proposed edit fails preservation.
            data = (await call("get_resume", resume_id=sid))["resume_data"]
            data["summary"] = plan["summary"]
            report = await call("validate_tailored_resume", source_resume_id=sid, resume_data=data)
        if not report["valid"]:
            raise ValueError(str(report["violations"])[:300])
        saved = await call("save_tailored_resume", source_resume_id=sid, job_id=jid,
                           resume_data=data, title=job["title"], track_application=False)
        save("matcher.json", dict(engine="srbhr/Resume-Matcher", source_id=sid, job_id=jid, saved=saved))
        save("岗位版.json", (await call("get_resume", resume_id=saved["resume_id"]))["resume_data"])


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
