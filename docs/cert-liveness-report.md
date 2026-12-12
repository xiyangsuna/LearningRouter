# 证书官方链接存活复核报告

生成时间：2026-12-12T13:42:10+00:00（UTC）
共 26 张证书：存活 23，失效 0，未知（反爬/超时/5xx）3，未检查 0。

判定口径：HEAD/Range 请求 2xx-3xx 为存活，404/410 为失效；401/403/5xx/超时记未知（官方站挡爬虫不等于链接失效），需人工点开复核。

## 已跳转（链接存活但地址变了）

- Databricks Certified Generative AI Engineer Associate（DB-GenAI）：https://www.databricks.com/learn/certification → https://www.databricks.com/learn/training/certification
- Snowflake SnowPro Core（SnowPro Core）：https://learn.snowflake.com/ → https://learn.snowflake.com/en/

## 明细

| 证书 | 代码 | 状态 | HTTP | 检查时间 | 官方链接 |
|---|---|---|---|---|---|
| AWS Certified AI Practitioner | AIF-C01 | 存活 | 200 | 2026-12-12T13:41:13+00:00 | https://aws.amazon.com/certification/certified-ai-practitioner/ |
| AWS Certified Machine Learning Engineer – Associate | MLA-C01 | 存活 | 200 | 2026-12-12T13:41:14+00:00 | https://aws.amazon.com/certification/certified-machine-learning-engineer-associate/ |
| AWS Certified Generative AI Developer – Professional | AIP-C01 | 存活 | 200 | 2026-12-12T13:41:15+00:00 | https://aws.amazon.com/certification/ |
| Microsoft Azure AI Fundamentals | AI-901 | 存活 | 200 | 2026-12-12T13:41:16+00:00 | https://learn.microsoft.com/en-us/credentials/certifications/azure-ai-fundamentals/ |
| Microsoft Azure AI Apps and Agents Developer Associate | AI-103 | 存活 | 200 | 2026-12-12T13:41:18+00:00 | https://learn.microsoft.com/en-us/credentials/certifications/azure-ai-engineer/ |
| Google Generative AI Leader | GenAI Leader | 存活 | 200 | 2026-12-12T13:41:18+00:00 | https://cloud.google.com/learn/certification/generative-ai-leader |
| Google Professional Machine Learning Engineer | PMLE | 存活 | 200 | 2026-12-12T13:41:20+00:00 | https://cloud.google.com/learn/certification/machine-learning-engineer |
| 腾讯云 AI 从业者认证 | TCA-AI | 存活 | 200 | 2026-12-12T13:41:21+00:00 | https://cloud.tencent.com/document/product/658/134069 |
| 腾讯云人工智能工程师认证 (TCCA) | TCCA-AI | 存活 | 200 | 2026-12-12T13:41:22+00:00 | https://cloud.tencent.com/document/product/658/134184 |
| 腾讯云人工智能前沿部署工程师 (FDE) | FDE | 存活 | 200 | 2026-12-12T13:41:24+00:00 | https://cloud.tencent.com/edu/training |
| 阿里云 ACP 人工智能工程师 | ACP-AI | 存活 | 200 | 2026-12-12T13:41:25+00:00 | https://edu.aliyun.com/certification |
| 华为 HCIP-AI | HCIP-AI | 存活 | 200 | 2026-12-12T13:41:30+00:00 | https://e.huawei.com/cn/talent/certification/ |
| 百度智能云 AI 相关认证 | BCE-AI | 存活 | 200 | 2026-12-12T13:41:33+00:00 | https://cloud.baidu.com/product/edu.html |
| Certified Kubernetes Administrator | CKA | 存活 | 200 | 2026-12-12T13:41:35+00:00 | https://training.linuxfoundation.org/certification/certified-kubernetes-administrator-cka/ |
| Certified Kubernetes Application Developer | CKAD | 存活 | 200 | 2026-12-12T13:41:36+00:00 | https://training.linuxfoundation.org/certification/certified-kubernetes-application-developer-ckad/ |
| Databricks Certified Machine Learning Associate | DB-MLA | 存活 | 200 | 2026-12-12T13:41:37+00:00 | https://www.databricks.com/learn/certification/machine-learning-associate |
| Databricks Certified Generative AI Engineer Associate | DB-GenAI | 存活 | 200 | 2026-12-12T13:41:37+00:00 | https://www.databricks.com/learn/certification |
| Snowflake SnowPro Core | SnowPro Core | 存活 | 200 | 2026-12-12T13:41:39+00:00 | https://learn.snowflake.com/ |
| NVIDIA Certified Associate: Generative AI LLMs | NCA-GENL | 存活 | 200 | 2026-12-12T13:41:41+00:00 | https://www.nvidia.com/en-us/training/ |
| Oracle Certified Professional: Java SE Developer | 1Z0-829 | 未知 | - | 2026-12-12T13:41:42+00:00 | https://education.oracle.com/java-se-17-developer/pexam_1Z0-829 |
| GitHub Foundations | GH-900 | 存活 | 200 | 2026-12-12T13:41:59+00:00 | https://learn.github.com/certifications |
| PMP 项目管理专业人士 | PMP | 未知 | 403 | 2026-12-12T13:42:00+00:00 | https://www.pmi.org/certifications/project-management-pmp |
| 软考 系统架构设计师 | 软考高级 | 未知 | 403 | 2026-12-12T13:42:01+00:00 | https://www.ruankao.org.cn/ |
| AWS Certified Machine Learning – Specialty（已退役） | MLS-C01 | 存活 | 200 | 2026-12-12T13:42:07+00:00 | https://aws.amazon.com/certification/certified-machine-learning-specialty/ |
| Microsoft Azure AI Engineer Associate（已退役） | AI-102 | 存活 | 200 | 2026-12-12T13:41:18+00:00 | https://learn.microsoft.com/en-us/credentials/certifications/azure-ai-engineer/ |
| TensorFlow Developer Certificate（已关闭） | TF-Cert | 存活 | 200 | 2026-12-12T13:42:08+00:00 | https://www.tensorflow.org/certificate |

复核命令：`python3 -m learn_signal_hub.cli cert-check`（顺序请求，带延迟，不并发轰炸官方站）。
