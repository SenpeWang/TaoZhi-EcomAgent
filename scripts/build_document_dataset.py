#!/usr/bin/env python3
"""生成 50 份正式企业文档的分页 HTML，供浏览器转图片后由 MCP 组装 PDF。"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path("/mnt/c/Users/84373/.dsh/mcp-pdf-files/docbuild")
DOCS = [
    ("GOV-001", "采购与供应商管理制度", "企业治理", 3, "采购申请、供应商准入、比价与合同履约"),
    ("GOV-002", "财务对账与结算管理制度", "企业治理", 3, "平台结算、对账差异与付款审批"),
    ("GOV-003", "库存盘点与差异处理制度", "企业治理", 2, "仓库盘点、差异归因与库存调整"),
    ("GOV-004", "权限申请与账号管理制度", "企业治理", 3, "账号开通、权限变更与离职回收"),
    ("GOV-005", "数据安全与客户信息脱敏制度", "企业治理", 3, "客户信息分级、脱敏与外部处理"),
    ("GOV-006", "文档与知识库管理制度", "企业治理", 2, "文档编制、评审、发布与版本控制"),
    ("GOV-007", "员工入职转正调岗离职交接制度", "企业治理", 2, "入转调离流程与交接清单"),
    ("GOV-008", "绩效管理与培训发展制度", "企业治理", 2, "目标设定、考核与能力发展"),
    ("GOV-009", "合规审计与整改制度", "企业治理", 3, "审计计划、问题分级与整改闭环"),
    ("GOV-010", "费用报销与预算管理制度", "企业治理", 3, "预算申请、费用报销与凭证管理"),
    ("SOP-001", "售后工单受理与升级 SOP", "业务 SOP", 2, "受理、分派、升级与回访"),
    ("SOP-002", "退货退款处理 SOP", "业务 SOP", 2, "退货申请、验收与退款"),
    ("SOP-003", "来料与成品质量检验 SOP", "业务 SOP", 2, "IQC、FQC 与 OQC 检验"),
    ("SOP-004", "贴膜与安装作业 SOP", "业务 SOP", 2, "清洁、贴膜、验收与异常处理"),
    ("SOP-005", "仓储收货上架与发货 SOP", "业务 SOP", 2, "收货、上架、拣货与复核"),
    ("SOP-006", "物流异常与破损处理 SOP", "业务 SOP", 2, "在途异常、破损与理赔"),
    ("SOP-007", "客服话术与禁语规范", "业务 SOP", 2, "首响、解释、升级与禁语"),
    ("SOP-008", "发票开具与结算 SOP", "业务 SOP", 2, "开票、红冲与结算对账"),
    ("SOP-009", "促销活动执行与复盘 SOP", "业务 SOP", 2, "活动配置、监控与复盘"),
    ("SOP-010", "设备日常维护与校准 SOP", "业务 SOP", 2, "点检、保养、校准与故障上报"),
    ("QUA-001", "保修政策执行手册", "售后与质量", 2, "保修范围、期限与免赔"),
    ("QUA-002", "退换货判定与赔付标准", "售后与质量", 2, "质量判责、运费与赔付"),
    ("QUA-003", "客诉升级与危机处理规范", "售后与质量", 2, "分级、响应与舆情"),
    ("QUA-004", "来料检验与供应商质量协议", "售后与质量", 2, "抽样、判定与供应商整改"),
    ("QUA-005", "成品抽检与质量追溯规范", "售后与质量", 2, "抽检、留样与追溯"),
    ("QUA-006", "产品召回与安全处置预案", "售后与质量", 3, "召回分级、通知与处置"),
    ("QUA-007", "维修服务与备件管理规范", "售后与质量", 2, "维修受理、备件与返修"),
    ("QUA-008", "售后数据分析与质量改进指南", "售后与质量", 2, "指标、归因与改进"),
    ("PRD-001", "充电器产品规格与协议指南", "产品与技术", 1, "功率、协议、接口与兼容"),
    ("PRD-002", "数据线与接口规格指南", "产品与技术", 1, "线材、电流与接口"),
    ("PRD-003", "移动电源产品规格指南", "产品与技术", 1, "容量、功率与安全"),
    ("PRD-004", "钢化膜产品规格与适配指南", "产品与技术", 1, "材质、厚度与适配"),
    ("PRD-005", "手机保护壳产品规格指南", "产品与技术", 1, "材质、磁吸与防护"),
    ("PRD-006", "音频设备产品规格指南", "产品与技术", 1, "编解码、降噪与续航"),
    ("PRD-007", "平板设备与配件规格指南", "产品与技术", 1, "屏幕、笔与键盘"),
    ("PRD-008", "穿戴设备与配件规格指南", "产品与技术", 1, "表带、充电与健康"),
    ("PRD-009", "机型适配与兼容矩阵手册", "产品与技术", 1, "机型、膜壳与充电"),
    ("PRD-010", "无线充电产品规格指南", "产品与技术", 1, "Qi2、磁吸与温控"),
    ("TRN-001", "新员工产品知识培训手册", "培训与运营", 2, "产品线、术语与常见问题"),
    ("TRN-002", "客服认证与考核指南", "培训与运营", 2, "认证标准、题库与考核"),
    ("TRN-003", "门店运营与陈列规范", "培训与运营", 1, "陈列、库存与体验"),
    ("TRN-004", "产品知识题库与解析（2026Q4）", "培训与运营", 2, "题库、解析与评分"),
    ("TRN-005", "价格调整与渠道通知手册", "培训与运营", 2, "调价、通知与执行"),
    ("TRN-006", "节假日发货与客服排班指引", "培训与运营", 1, "排班、截单与应急"),
    ("STD-001", "USB PD 充电协议合规指南", "标准与合规", 1, "PD3.1、EPR 与线材"),
    ("STD-002", "Qi2 无线充电合规指南", "标准与合规", 1, "Qi2、磁吸与认证"),
    ("STD-003", "欧盟通用充电器指令合规手册", "标准与合规", 1, "2022/2380 与 USB-C"),
    ("STD-004", "消费者权益与售后合规指南", "标准与合规", 2, "七日无理由与三包"),
    ("STD-005", "广告宣传与价格合规指南", "标准与合规", 2, "宣传用语、价格与证据"),
    ("STD-006", "数据安全与个人信息保护合规指南", "标准与合规", 3, "最小必要、授权与留存"),
]
CHAPTERS = ["目的与适用范围", "职责与权限", "术语与定义", "业务流程", "关键控制点", "记录与表单",
            "异常处理", "绩效指标", "培训与沟通", "审计与改进", "附录与参考"]
ROLES = ["业务负责人", "部门主管", "质量专员", "客服专员", "仓储主管", "系统管理员"]
KPIS = ["及时率", "准确率", "一次通过率", "客户满意度", "整改闭环率"]
REFERENCES = [
    "USB-IF, USB Power Delivery Specification 3.1",
    "Wireless Power Consortium, Qi / Qi2 Standards",
    "Directive (EU) 2022/2380 (Common Charger)",
    "中华人民共和国消费者权益保护法",
    "ISO 9001:2026 质量管理体系要求",
]
CSS = '''
@page { size: A4; margin: 0; }
*{box-sizing:border-box}
body{margin:0;font-family:'Noto Sans SC','Microsoft YaHei',sans-serif;color:#1f2937}
.page{width:794px;height:1123px;padding:64px 60px;background:#fff;position:relative;overflow:hidden}
.cover{background:#0f2d52;color:#fff;display:flex;flex-direction:column;justify-content:center}
.cover .brand{font-size:14px;letter-spacing:3px;opacity:.75}
.cover .rule{width:72px;height:4px;background:#f59e0b;margin:26px 0}
.cover h1{font-size:36px;line-height:1.35;margin:0 0 18px}
.cover .meta{font-size:14px;line-height:2;opacity:.9}
h2{font-size:23px;color:#0f2d52;border-bottom:3px solid #0f2d52;padding-bottom:9px;margin:0 0 20px}
h3{font-size:15px;color:#0f2d52;margin:20px 0 8px}
p{font-size:12.5px;line-height:1.9;margin:0 0 10px;text-align:justify}
table{width:100%;border-collapse:collapse;margin:10px 0 14px;font-size:11.5px}
th{background:#0f2d52;color:#fff;padding:7px;text-align:left}
td{border:1px solid #d1d5db;padding:6px 7px}
tr:nth-child(even) td{background:#f3f6fa}
.note{background:#fff7e6;border-left:4px solid #f59e0b;padding:10px 12px;font-size:11.5px;line-height:1.8;margin:12px 0}
.check li{font-size:12.5px;line-height:2.1;list-style:none}
.check li:before{content:"☐";margin-right:8px;color:#0f2d52}
.toc li{font-size:13px;line-height:2.1;border-bottom:1px dotted #cbd5e1;list-style:none;display:flex;justify-content:space-between}
.toc{padding-left:0}
.footer{position:absolute;left:60px;right:60px;bottom:28px;font-size:10px;color:#64748b;border-top:1px solid #cbd5e1;padding-top:7px;display:flex;justify-content:space-between}
.pageno{position:absolute;right:60px;bottom:48px;font-size:11px;color:#0f2d52}
'''


def page(inner: str, no: int, footer: str) -> str:
    """构建 page 页面。"""
    return f'<section class="page">{inner}<div class="footer"><span>{footer}</span><span>膜法工坊</span></div><div class="pageno">{no}</div></section>'


def cover(code, title, category, level) -> str:
    """构建 cover 页面。"""
    return f'''<section class="page cover"><div class="brand">膜法工坊 · 企业知识中心</div><div class="rule"></div>
<h1>{title}</h1><div class="meta">文件编号：{code}<br>版本：V1.0　密级：{"L" + str(level) + " 内部" if level < 3 else "L3 机密"}<br>生效日期：2026-12-03<br>编制：企业知识中心　审核：质量管理部　批准：管理者代表</div></section>'''


def control(code, title, category, level, scope) -> str:
    """构建 control 页面。"""
    return page(f'''<h2>文件控制信息</h2><table><tr><th>项目</th><th>内容</th></tr>
<tr><td>文件名称</td><td>{title}</td></tr><tr><td>文件编号</td><td>{code}</td></tr><tr><td>所属类别</td><td>{category}</td></tr>
<tr><td>版本</td><td>V1.0</td></tr><tr><td>生效日期</td><td>2026-12-03</td></tr><tr><td>密级</td><td>L{level}</td></tr>
<tr><td>归口部门</td><td>企业知识中心</td></tr><tr><td>适用范围</td><td>{scope}</td></tr></table>
<h3>修订记录</h3><table><tr><th>版本</th><th>日期</th><th>修订内容</th><th>编制</th></tr><tr><td>V1.0</td><td>2026-12-03</td><td>首次发布，建立流程、职责、控制点与记录要求。</td><td>企业知识中心</td></tr></table>
<div class="note">本文件用于企业内部培训、业务执行与审计核对。示例数据仅用于演示，具体业务以公司正式制度与授权审批为准。</div>''', 2, f"{code} · V1.0 · L{level}")


def summary(code, title, category, scope):


    """执行 summary 步骤。"""
    return page(f'''<h2>文件摘要</h2><p>{title}用于规范{scope}相关的职责、流程、控制点与记录要求。本文件共十一章，覆盖从业务启动、审批、执行、复核到异常处理与审计改进的完整链路。</p>
<table><tr><th>章节</th><th>主要内容</th><th>使用角色</th></tr>
<tr><td>第 1–3 章</td><td>目的范围、职责权限、术语定义</td><td>全员</td></tr>
<tr><td>第 4–6 章</td><td>业务流程、关键控制点、记录表单</td><td>执行与复核岗位</td></tr>
<tr><td>第 7–8 章</td><td>异常处理、绩效指标</td><td>主管与质量人员</td></tr>
<tr><td>第 9–11 章</td><td>培训沟通、审计改进、附录参考</td><td>管理者与审计人员</td></tr></table>
<div class="note">执行本文件前，请确认所在岗位、授权范围与当前有效版本；对未覆盖的特殊情形，按升级审批流程处理。</div>''', 4, f"{code} · 文件摘要")


def toc(chapters) -> str:
    """构建 toc 页面。"""
    rows = "".join(f"<li><span>{i+1}. {name}</span><span>{5+i*4}</span></li>" for i, name in enumerate(chapters))
    return page(f'<h2>目录</h2><ul class="toc">{rows}</ul><h3>阅读说明</h3><p>本文件按“目的范围—职责—流程—控制点—记录—异常—指标—审计”的结构编写。执行人员应先确认适用范围与本岗位职责，再按流程节点使用对应表单。</p>', 3, "目录")


def chapter_pages(code, title, category, scope, chapters, level):


    """执行 chapter_pages 步骤。"""
    pages = []
    no = 5
    for ci, chapter in enumerate(chapters):
        rows = "".join(f"<tr><td>{i+1}</td><td>{chapter}控制项 {i+1}</td><td>{scope}</td><td>{ROLES[(ci+i)%len(ROLES)]}</td></tr>" for i in range(6))
        body = f'''<h2>{ci+1}. {chapter}</h2>
<p>{title}在“{chapter}”环节的执行目标是确保业务动作可追溯、责任可界定、风险可控制。本环节适用于{scope}。责任部门应依据本文件建立岗位操作清单，并在系统中保留审批、执行与复核记录。</p>
<p>执行人员应在开始前确认输入资料完整，包括申请单、业务编号、授权范围与相关附件；对缺失或冲突的信息，应退回补充或升级至部门主管确认，不得凭经验直接处理。</p>
<p>质量控制要求：关键节点实行双人复核；涉及金额、权限、客户信息与对外承诺的事项，必须留存审批记录与原文依据。发现异常时按异常处理章节执行，并在当日完成系统登记。</p>
<div class="note">控制要点：{chapter}相关操作必须在授权范围内完成；越权操作、跳过审批或修改原始记录均视为违规。</div>'''
        pages.append(page(body, no, f"{code} · {chapter}")); no += 1
        pages.append(page(f'''<h2>{ci+1}.{1} {chapter}控制表</h2><table><tr><th>序号</th><th>控制项</th><th>适用场景</th><th>责任角色</th></tr>{rows}</table>
<h3>记录要求</h3><p>本环节至少保留申请记录、审批记录、执行记录与复核记录。记录应包含业务编号、操作人、时间、结果与异常说明，保存期限按公司档案制度执行。</p>''', no, f"{code} · {chapter}")); no += 1
        pages.append(page(f'''<h2>{ci+1}.{2} {chapter}执行步骤</h2><ol>
<li>接收任务并核对业务编号、授权范围与附件完整性。</li><li>按标准模板填写信息，系统校验必填项与逻辑关系。</li>
<li>提交审批；审批人核对依据与金额/权限边界后签署意见。</li><li>执行操作并保存凭证；需复核的事项由第二人复核。</li>
<li>完成系统回填，异常事项转入异常处理流程并跟踪闭环。</li></ol>
<h3>关键指标</h3><table><tr><th>指标</th><th>目标</th><th>统计口径</th></tr>
<tr><td>及时率</td><td>≥95%</td><td>按承诺时限完成的任务占比</td></tr><tr><td>准确率</td><td>≥98%</td><td>一次提交无差错任务占比</td></tr><tr><td>闭环率</td><td>100%</td><td>异常事项完成整改并验证的比例</td></tr></table>''', no, f"{code} · {chapter}")); no += 1
        chart = ""
        if ci % 3 == 0:
            chart = f'''<div><svg width="650" height="220" viewBox="0 0 650 220" xmlns="http://www.w3.org/2000/svg"><rect width="650" height="220" fill="#f8fafc"/>
<text x="16" y="24" font-size="13" fill="#0f2d52" font-weight="bold">{chapter}月度执行趋势（示例数据）</text>
<line x1="40" y1="190" x2="620" y2="190" stroke="#cbd5e1"/><polyline points="50,160 150,140 250,150 350,110 450,95 550,80 610,70" fill="none" stroke="#0f2d52" stroke-width="3"/>
<g fill="#64748b" font-size="10"><text x="45" y="208">1月</text><text x="145" y="208">3月</text><text x="245" y="208">5月</text><text x="345" y="208">7月</text><text x="445" y="208">9月</text><text x="545" y="208">11月</text></g></svg></div>'''
        pages.append(page(f'''<h2>{ci+1}.{3} {chapter}检查表与趋势</h2><ul class="check">
<li>输入资料完整，业务编号与授权范围一致</li><li>审批记录完整，金额/权限在授权边界内</li><li>执行凭证已归档，系统回填及时</li>
<li>异常事项已登记并明确责任人</li><li>客户信息与敏感数据按密级处理</li><li>复核人独立完成复核并签字</li></ul>{chart}
<div class="note">检查表由岗位自检、部门复核与审计抽查共同使用；示例数据不构成经营结论。</div>''', no, f"{code} · {chapter}")); no += 1
    return pages


def appendix(code, title, category, level):


    """执行 appendix 步骤。"""
    refs = "".join(f"<li>{item}</li>" for item in REFERENCES)
    return page(f'''<h2>附录 A　术语与记录清单</h2><table><tr><th>术语</th><th>说明</th></tr>
<tr><td>受控文件</td><td>经审批发布、具有版本与密级标识的文件</td></tr><tr><td>关键控制点</td><td>对质量、合规或客户权益有重大影响的流程节点</td></tr>
<tr><td>复核</td><td>由非执行人独立检查输入、过程与结果</td></tr><tr><td>闭环</td><td>问题完成处理、验证并归档的状态</td></tr></table>
<h3>记录清单</h3><p>申请单、审批记录、执行记录、复核记录、异常处理单、培训签到表、审计整改报告。</p>
<h3>参考来源</h3><ul>{refs}</ul>
<div class="note">本文件为 {category} 类企业文档，密级 L{level}；未经授权不得外传或用于对外承诺。</div>''', 49, f"{code} · 附录")


def approval(code):


    """执行 approval 步骤。"""
    return page('''<h2>附录 B　审批与发布</h2><table><tr><th>角色</th><th>姓名/岗位</th><th>意见</th><th>日期</th></tr>
<tr><td>编制</td><td>企业知识中心</td><td>同意发布</td><td>2026-12-03</td></tr>
<tr><td>审核</td><td>质量管理部</td><td>符合制度要求</td><td>2026-12-03</td></tr>
<tr><td>批准</td><td>管理者代表</td><td>批准发布</td><td>2026-12-03</td></tr></table>
<p>发布范围：公司内部授权员工。文件一经发布，旧版本同时废止；修订须按文档管理制度重新审批。</p>
<div class="note">本页为文件发布审批页，与正文具有同等效力。</div>''', 50, f"{code} · 审批页")


def main():


    """执行 main 步骤。"""
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = []
    for code, title, category, level, scope in DOCS:
        doc_dir = OUT / code.lower()
        doc_dir.mkdir(exist_ok=True)
        pages = [cover(code, title, category, level), control(code, title, category, level, scope), toc(CHAPTERS), summary(code, title, category, scope)]
        pages += chapter_pages(code, title, category, scope, CHAPTERS, level)
        pages += [appendix(code, title, category, level), approval(code)]
        assert len(pages) == 50, (code, len(pages))
        html_head = f'<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>'
        for index, content in enumerate(pages, start=1):
            (doc_dir / f"page-{index:02d}.html").write_text(html_head + content + "</body></html>", encoding="utf-8")
        manifest.append({"code": code, "title": title, "category": category, "level": level, "pages": 50,
                         "dir": str(doc_dir.name)})
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("docs", len(manifest), "pages", len(manifest) * 50, "out", OUT)


if __name__ == "__main__":
    main()