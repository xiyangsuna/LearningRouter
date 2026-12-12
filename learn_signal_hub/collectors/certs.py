"""证书目录采集器：20+ 张证书的结构化目录（含退役状态与替代指向）。

目录人工维护、官方链接逐个实测（2026-12-12）。退役证书不删除：
标注 status=retired 并给出替代（replaced_by），给学员避坑。
证书状态月度人工复核；脚本侧只保证目录完整性（测试覆盖）。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..models import LearningItem
from .rss_aggregator import tag_item

VERIFIED_AT = "2026-12-12"

# name / issuer / code / level / validity / skills / official_url / status / replaced_by
CERT_CATALOG: list[dict] = [
    {"name": "AWS Certified AI Practitioner", "issuer": "AWS", "code": "AIF-C01",
     "level": "入门", "validity": "3 年", "skills": ["AI", "LLM", "Eval"],
     "official_url": "https://aws.amazon.com/certification/certified-ai-practitioner/",
     "status": "active", "replaced_by": ""},
    {"name": "AWS Certified Machine Learning Engineer – Associate", "issuer": "AWS", "code": "MLA-C01",
     "level": "中级", "validity": "3 年", "skills": ["AI", "Data", "Eval"],
     "official_url": "https://aws.amazon.com/certification/certified-machine-learning-engineer-associate/",
     "status": "active", "replaced_by": ""},
    {"name": "AWS Certified Generative AI Developer – Professional", "issuer": "AWS", "code": "AIP-C01",
     "level": "专业级", "validity": "3 年", "skills": ["LLM", "Agent", "RAG", "Eval"],
     "official_url": "https://aws.amazon.com/certification/",
     "status": "active", "replaced_by": ""},
    {"name": "Microsoft Azure AI Fundamentals", "issuer": "Microsoft", "code": "AI-901",
     "level": "入门", "validity": "1 年（可续期）", "skills": ["AI", "LLM"],
     "official_url": "https://learn.microsoft.com/en-us/credentials/certifications/azure-ai-fundamentals/",
     "status": "active", "replaced_by": ""},
    {"name": "Microsoft Azure AI Apps and Agents Developer Associate", "issuer": "Microsoft", "code": "AI-103",
     "level": "中级", "validity": "1 年（可续期）", "skills": ["Agent", "RAG", "MCP", "LLM"],
     "official_url": "https://learn.microsoft.com/en-us/credentials/certifications/azure-ai-engineer/",
     "status": "active", "replaced_by": ""},
    {"name": "Google Generative AI Leader", "issuer": "Google Cloud", "code": "GenAI Leader",
     "level": "入门", "validity": "以官网为准", "skills": ["AI", "LLM", "Career"],
     "official_url": "https://cloud.google.com/learn/certification/generative-ai-leader",
     "status": "active", "replaced_by": ""},
    {"name": "Google Professional Machine Learning Engineer", "issuer": "Google Cloud", "code": "PMLE",
     "level": "专业级", "validity": "2 年", "skills": ["AI", "Data", "DevOps"],
     "official_url": "https://cloud.google.com/learn/certification/machine-learning-engineer",
     "status": "active", "replaced_by": ""},
    {"name": "腾讯云 AI 从业者认证", "issuer": "腾讯云", "code": "TCA-AI",
     "level": "入门", "validity": "以官网为准", "skills": ["AI", "LLM"],
     "official_url": "https://cloud.tencent.com/document/product/658/134069",
     "status": "active", "replaced_by": ""},
    {"name": "腾讯云人工智能工程师认证 (TCCA)", "issuer": "腾讯云", "code": "TCCA-AI",
     "level": "中级", "validity": "以官网为准", "skills": ["AI", "Python", "LLM"],
     "official_url": "https://cloud.tencent.com/document/product/658/134184",
     "status": "active", "replaced_by": ""},
    {"name": "腾讯云人工智能前沿部署工程师 (FDE)", "issuer": "腾讯云", "code": "FDE",
     "level": "高级", "validity": "以官网为准", "skills": ["FDE", "Agent", "Eval"],
     "official_url": "https://cloud.tencent.com/edu/training",
     "status": "active", "replaced_by": ""},
    {"name": "阿里云 ACP 人工智能工程师", "issuer": "阿里云", "code": "ACP-AI",
     "level": "中级", "validity": "2 年", "skills": ["AI", "LLM", "Java"],
     "official_url": "https://edu.aliyun.com/certification",
     "status": "active", "replaced_by": ""},
    {"name": "华为 HCIP-AI", "issuer": "华为", "code": "HCIP-AI",
     "level": "中级", "validity": "3 年", "skills": ["AI", "Data"],
     "official_url": "https://e.huawei.com/cn/talent/certification/",
     "status": "active", "replaced_by": ""},
    {"name": "百度智能云 AI 相关认证", "issuer": "百度智能云", "code": "BCE-AI",
     "level": "中级", "validity": "以官网为准", "skills": ["AI", "LLM"],
     "official_url": "https://cloud.baidu.com/product/edu.html",
     "status": "active", "replaced_by": ""},
    {"name": "Certified Kubernetes Administrator", "issuer": "Linux Foundation", "code": "CKA",
     "level": "中级", "validity": "2 年", "skills": ["DevOps", "Backend"],
     "official_url": "https://training.linuxfoundation.org/certification/certified-kubernetes-administrator-cka/",
     "status": "active", "replaced_by": ""},
    {"name": "Certified Kubernetes Application Developer", "issuer": "Linux Foundation", "code": "CKAD",
     "level": "中级", "validity": "2 年", "skills": ["DevOps", "Backend"],
     "official_url": "https://training.linuxfoundation.org/certification/certified-kubernetes-application-developer-ckad/",
     "status": "active", "replaced_by": ""},
    {"name": "Databricks Certified Machine Learning Associate", "issuer": "Databricks", "code": "DB-MLA",
     "level": "中级", "validity": "2 年", "skills": ["AI", "Data"],
     "official_url": "https://www.databricks.com/learn/certification/machine-learning-associate",
     "status": "active", "replaced_by": ""},
    {"name": "Databricks Certified Generative AI Engineer Associate", "issuer": "Databricks", "code": "DB-GenAI",
     "level": "中级", "validity": "2 年", "skills": ["LLM", "RAG", "Eval"],
     "official_url": "https://www.databricks.com/learn/certification",
     "status": "active", "replaced_by": ""},
    {"name": "Snowflake SnowPro Core", "issuer": "Snowflake", "code": "SnowPro Core",
     "level": "中级", "validity": "2 年", "skills": ["Data", "Backend"],
     "official_url": "https://learn.snowflake.com/",
     "status": "active", "replaced_by": ""},
    {"name": "NVIDIA Certified Associate: Generative AI LLMs", "issuer": "NVIDIA", "code": "NCA-GENL",
     "level": "中级", "validity": "以官网为准", "skills": ["LLM", "AI"],
     "official_url": "https://www.nvidia.com/en-us/training/",
     "status": "active", "replaced_by": ""},
    {"name": "Oracle Certified Professional: Java SE Developer", "issuer": "Oracle", "code": "1Z0-829",
     "level": "中级", "validity": "长期有效", "skills": ["Java", "Backend"],
     "official_url": "https://education.oracle.com/java-se-17-developer/pexam_1Z0-829",
     "status": "active", "replaced_by": ""},
    {"name": "GitHub Foundations", "issuer": "GitHub", "code": "GH-900",
     "level": "入门", "validity": "以官网为准", "skills": ["Project", "DevOps"],
     "official_url": "https://learn.github.com/certifications",
     "status": "active", "replaced_by": ""},
    {"name": "PMP 项目管理专业人士", "issuer": "PMI", "code": "PMP",
     "level": "高级", "validity": "3 年（PDU 续期）", "skills": ["Career", "FDE"],
     "official_url": "https://www.pmi.org/certifications/project-management-pmp",
     "status": "active", "replaced_by": ""},
    {"name": "软考 系统架构设计师", "issuer": "工信部", "code": "软考高级",
     "level": "高级", "validity": "长期有效", "skills": ["Backend", "Java", "FDE"],
     "official_url": "https://www.ruankao.org.cn/",
     "status": "active", "replaced_by": ""},
    {"name": "AWS Certified Machine Learning – Specialty（已退役）", "issuer": "AWS", "code": "MLS-C01",
     "level": "专业级", "validity": "2026-03-31 退役", "skills": ["AI", "Data"],
     "official_url": "https://aws.amazon.com/certification/certified-machine-learning-specialty/",
     "status": "retired", "replaced_by": "MLA-C01 / AIF-C01 / AIP-C01"},
    {"name": "Microsoft Azure AI Engineer Associate（已退役）", "issuer": "Microsoft", "code": "AI-102",
     "level": "中级", "validity": "2026-06-30 退役", "skills": ["LLM", "RAG"],
     "official_url": "https://learn.microsoft.com/en-us/credentials/certifications/azure-ai-engineer/",
     "status": "retired", "replaced_by": "AI-103 / AI-901"},
    {"name": "TensorFlow Developer Certificate（已关闭）", "issuer": "Google", "code": "TF-Cert",
     "level": "中级", "validity": "2024 年关闭考试", "skills": ["AI", "Python"],
     "official_url": "https://www.tensorflow.org/certificate",
     "status": "retired", "replaced_by": "Google Professional ML Engineer"},
]


def cert_catalog() -> list[dict]:
    """证书目录副本（结构化数据，供站点证书频道与测试使用）。"""
    return [dict(c) for c in CERT_CATALOG]


def cert_to_item(cert: dict) -> LearningItem:
    status = cert.get("status", "active")
    summary = (f"{cert['issuer']} · {cert['level']} · 有效期 {cert['validity']} · "
               f"技能 {'、'.join(cert['skills'])}")
    if status == "retired":
        summary += f"。⚠ 已退役，不可再报考；替代：{cert.get('replaced_by', '')}。"
    item = LearningItem(
        title=f"{cert['name']}（{cert['code']}）", url=cert["official_url"],
        source="certs", source_type="cert", platform=cert["issuer"],
        summary=summary, author=cert["issuer"],
        tags=["Cert", "Career", *cert["skills"]],
        published_at=VERIFIED_AT,
        heat=50.0 if status == "active" else 5.0,
        extra={"cert_name": cert["name"], "issuer": cert["issuer"], "code": cert["code"],
               "level": cert["level"], "validity": cert["validity"],
               "status": status, "replaced_by": cert.get("replaced_by", ""),
               "official_url": cert["official_url"], "last_verified_at": VERIFIED_AT,
               "cert_skills": list(cert["skills"])})
    item = tag_item(item)
    item.tags = sorted({"Cert", "Career", *cert["skills"]})
    item.skills = list(cert["skills"])
    return item


def fetch_certs() -> list[LearningItem]:
    """证书目录即数据（人工维护）；联网校验链接在月度复核脚本里做。"""
    return [cert_to_item(c) for c in CERT_CATALOG]


def sample_items() -> list[LearningItem]:
    return fetch_certs()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="证书目录（20+ 张，含退役状态）")
    p.add_argument("--active-only", action="store_true", help="只输出在考证书")
    p.add_argument("--output", help="把 JSON 写到文件")
    args = p.parse_args(argv)
    items = fetch_certs()
    if args.active_only:
        items = [i for i in items if i.extra.get("status") == "active"]
    text = json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"已写入 {args.output}，共 {len(items)} 张")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
