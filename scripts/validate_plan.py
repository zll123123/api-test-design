#!/usr/bin/env python3
"""Validate structural traceability in an api-case-design Markdown plan."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path


API_ID_RE = re.compile(r"API-\d+")
STEP_ID_RE = re.compile(r"(?:CORE|COMMON|EXT)-\d+-S\d+")
BASE_STEP_RE = re.compile(r"(?:CORE|COMMON)-\d+-S\d+")
EA_ID_RE = re.compile(r"EA-\d+")
ISSUE_ID_RE = re.compile(r"ISSUE-\d+")
AUX_ROW_RE = re.compile(r"(?:ISSUE|DECISION|PREP|FILE|RISK|USER|INTERACTION)-[A-Z0-9-]+")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
DIMENSIONS = ("字段约束", "查询能力", "访问控制", "业务规则", "执行语义")
CONCLUSIONS = {"正常已覆盖", "需扩展", "待确认", "阻塞", "不适用"}


@dataclass(frozen=True)
class Operation:
    method: str
    path: str
    function: str
    applicable: bool

    @property
    def signature(self) -> str:
        return normalize(f"{self.method} {self.path}")


def normalize(value: str) -> str:
    return " ".join(value.replace("`", "").split())


def cells(line: str) -> list[str]:
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return []
    return [part.strip() for part in stripped[1:-1].split("|")]


def parse_operation_ref(value: str) -> tuple[str, str] | None:
    match = re.fullmatch(r"(API-\d+)\s*[；;]\s*(.+)", normalize(value))
    if not match:
        return None
    return match.group(1), normalize(match.group(2))


def validate_text(text: str) -> tuple[list[str], dict[str, int]]:
    errors: list[str] = []
    operations: dict[str, Operation] = {}
    signatures: dict[str, str] = {}
    steps: dict[str, tuple[str, str]] = {}
    step_rows = 0
    ea_ids: set[str] = set()
    ea_coverage: dict[str, str] = {}
    dispositions = {conclusion: 0 for conclusion in CONCLUSIONS}
    common_links: dict[str, bool] = {}
    common_link_values: dict[str, str] = {}
    ext_links: dict[str, str] = {}
    issue_ids: set[str] = set()
    ea_step_refs: list[tuple[int, str, str, str]] = []
    ea_issue_refs: list[tuple[int, str, str]] = []
    ea_operation_step_checks: list[tuple[int, str, str, str, list[str]]] = []
    auxiliary_refs: list[tuple[int, str, str]] = []
    current_common: str | None = None
    current_ext: str | None = None

    for line_number, line in enumerate(text.splitlines(), start=1):
        heading = re.match(r"^#{3,4}\s+(COMMON-\d+)\b", line)
        if heading:
            current_common = heading.group(1)
            current_ext = None
            common_links.setdefault(current_common, False)
        elif ext_heading := re.match(r"^#{3,4}\s+(EXT-\d+)\b", line):
            current_common = None
            current_ext = ext_heading.group(1)
            ext_links.setdefault(current_ext, "")
        elif re.match(r"^#{2,4}\s+", line):
            current_common = None
            current_ext = None

        row = cells(line)
        if not row:
            continue

        if current_common and row[0] == "关联扩展分析/路径":
            common_links[current_common] = len(row) > 1 and bool(row[1]) and "<" not in row[1]
            common_link_values[current_common] = row[1] if len(row) > 1 else ""

        if current_ext and row[0] == "关联适用性分析":
            ext_links[current_ext] = row[1] if len(row) > 1 else ""

        if ISSUE_ID_RE.fullmatch(row[0]):
            issue_ids.add(row[0])

        if AUX_ROW_RE.fullmatch(row[0]):
            for cell in row[1:]:
                if not API_ID_RE.search(cell):
                    continue
                for ref in re.split(r"<br\s*/?>", cell, flags=re.IGNORECASE):
                    if API_ID_RE.search(ref):
                        auxiliary_refs.append((line_number, row[0], ref.strip()))

        if ISSUE_ID_RE.fullmatch(row[0]):
            continue

        if API_ID_RE.fullmatch(row[0]):
            if len(row) < 10:
                errors.append(f"L{line_number}: {row[0]} 接口清单列数不足")
                continue
            api_id = row[0]
            method = normalize(row[3]).upper()
            path = normalize(row[4])
            if method not in METHODS:
                errors.append(f"L{line_number}: {api_id} Method 无效：{row[3]}")
            if api_id in operations:
                errors.append(f"L{line_number}: API ID 重复：{api_id}")
                continue
            operation = Operation(
                method=method,
                path=path,
                function=normalize(row[5]),
                applicable="NOT_APPLICABLE" not in row[-1],
            )
            operations[api_id] = operation
            if operation.signature in signatures:
                errors.append(
                    f"L{line_number}: {api_id} 与 {signatures[operation.signature]} 的 Method + Path 重复"
                )
            else:
                signatures[operation.signature] = api_id
            continue

        if STEP_ID_RE.fullmatch(row[0]):
            step_rows += 1
            if len(row) < 4:
                errors.append(f"L{line_number}: {row[0]} 步骤列数不足")
                continue
            step_id = row[0]
            if step_id in steps:
                errors.append(f"L{line_number}: 步骤 ID 重复：{step_id}")
                continue
            call = normalize(row[3])
            refs = API_ID_RE.findall(call)
            if len(refs) != 1 or any(mark in call for mark in ("～", "~", "、", ",")):
                errors.append(
                    f"L{line_number}: {step_id} 必须只写一个“API ID；Method Path”，当前为：{row[3]}"
                )
                continue
            parsed = parse_operation_ref(call)
            if not parsed:
                errors.append(
                    f"L{line_number}: {step_id} 调用接口格式应为“API-xxx；METHOD /path”"
                )
                continue
            api_id, actual_signature = parsed
            operation = operations.get(api_id)
            if not operation:
                errors.append(f"L{line_number}: {step_id} 引用了未知 API ID：{api_id}")
                continue
            if actual_signature != operation.signature:
                errors.append(
                    f"L{line_number}: {step_id} 的 {api_id} 签名为“{actual_signature}”，清单为“{operation.signature}”"
                )
                continue
            steps[step_id] = (api_id, actual_signature)
            continue

        if EA_ID_RE.fullmatch(row[0]):
            if len(row) < 8:
                errors.append(f"L{line_number}: {row[0]} EA 列数不足")
                continue
            ea_id = row[0]
            if ea_id in ea_ids:
                errors.append(f"L{line_number}: EA ID 重复：{ea_id}")
                continue
            ea_ids.add(ea_id)
            refs = [part for part in re.split(r"<br\s*/?>", row[2], flags=re.IGNORECASE) if part.strip()]
            if not refs:
                errors.append(f"L{line_number}: {ea_id} 未关联接口")
            valid_api_ids: list[str] = []
            for ref in refs:
                parsed = parse_operation_ref(ref)
                if not parsed:
                    errors.append(
                        f"L{line_number}: {ea_id} 接口格式应为“API-xxx；METHOD /path”，多接口用 <br> 分隔"
                    )
                    continue
                api_id, actual_signature = parsed
                operation = operations.get(api_id)
                if not operation:
                    errors.append(f"L{line_number}: {ea_id} 引用了未知 API ID：{api_id}")
                    continue
                if actual_signature != operation.signature:
                    errors.append(
                        f"L{line_number}: {ea_id} 的 {api_id} 签名与接口清单不一致"
                    )
                if api_id in ea_coverage:
                    errors.append(
                        f"L{line_number}: {api_id} 同时出现在 {ea_coverage[api_id]} 和 {ea_id}"
                    )
                else:
                    ea_coverage[api_id] = ea_id
                valid_api_ids.append(api_id)

            for offset, dimension in enumerate(DIMENSIONS, start=3):
                value = normalize(row[offset])
                match = re.fullmatch(
                    r"(正常已覆盖|需扩展|待确认|阻塞|不适用)\s*[：:]\s*(.+)", value
                )
                if not match:
                    errors.append(
                        f"L{line_number}: {ea_id} 的“{dimension}”必须以主结论和冒号开头"
                    )
                    continue
                conclusion, mapping = match.groups()
                dispositions[conclusion] += len(valid_api_ids)
                if any(mark in mapping for mark in ("～", "~")):
                    errors.append(
                        f"L{line_number}: {ea_id} 的“{dimension}”必须逐个列出步骤，不能使用范围"
                    )
                if conclusion == "正常已覆盖" and not BASE_STEP_RE.search(mapping):
                    errors.append(
                        f"L{line_number}: {ea_id} 的“{dimension}”正常已覆盖但未关联具体 Core/Common 步骤"
                    )
                elif conclusion == "需扩展" and not re.search(r"EXT-\d+-S\d+", mapping):
                    errors.append(
                        f"L{line_number}: {ea_id} 的“{dimension}”需扩展但未关联具体 EXT 步骤"
                    )
                elif conclusion in {"待确认", "阻塞"} and not ISSUE_ID_RE.search(mapping):
                    errors.append(
                        f"L{line_number}: {ea_id} 的“{dimension}”{conclusion}但未关联 ISSUE"
                    )
                elif conclusion == "不适用" and mapping in {"无", "不适用"}:
                    errors.append(
                        f"L{line_number}: {ea_id} 的“{dimension}”不适用但未写能力依据"
                    )
                if conclusion in {"正常已覆盖", "需扩展"}:
                    step_refs = STEP_ID_RE.findall(mapping)
                    for step_ref in step_refs:
                        ea_step_refs.append((line_number, ea_id, dimension, step_ref))
                    for api_id in valid_api_ids:
                        ea_operation_step_checks.append(
                            (line_number, ea_id, dimension, api_id, step_refs)
                        )
                elif conclusion in {"待确认", "阻塞"}:
                    for issue_ref in ISSUE_ID_RE.findall(mapping):
                        ea_issue_refs.append((line_number, ea_id, issue_ref))

    for api_id, operation in operations.items():
        if not operation.applicable:
            continue
        if api_id not in ea_coverage:
            errors.append(f"{api_id} 缺少包含五个分析单元的 EA 行")

    for common_id, has_link in common_links.items():
        if not has_link:
            errors.append(f"{common_id} 缺少有效的“关联扩展分析/路径”")
            continue
        link_value = common_link_values.get(common_id, "")
        if any(mark in link_value for mark in ("～", "~")):
            errors.append(f"{common_id} 的关联 EA 必须逐个列出，不能使用范围")
        linked_ea = EA_ID_RE.findall(link_value)
        if not linked_ea:
            errors.append(f"{common_id} 的“关联扩展分析/路径”未列出 EA ID")
        for ea_id in linked_ea:
            if ea_id not in ea_ids:
                errors.append(f"{common_id} 引用了不存在的 {ea_id}")

    for ext_id, link_value in ext_links.items():
        if any(mark in link_value for mark in ("～", "~")):
            errors.append(f"{ext_id} 的关联 EA 必须逐个列出，不能使用范围")
        linked_ea = EA_ID_RE.findall(link_value)
        if not linked_ea:
            errors.append(f"{ext_id} 缺少有效的“关联适用性分析”")
        for ea_id in linked_ea:
            if ea_id not in ea_ids:
                errors.append(f"{ext_id} 引用了不存在的 {ea_id}")

    for line_number, ea_id, dimension, step_ref in ea_step_refs:
        if step_ref not in steps:
            errors.append(
                f"L{line_number}: {ea_id} 的“{dimension}”引用了不存在或校验失败的步骤 {step_ref}"
            )

    for line_number, ea_id, dimension, api_id, step_refs in ea_operation_step_checks:
        if not any(steps.get(step_ref, (None,))[0] == api_id for step_ref in step_refs):
            errors.append(
                f"L{line_number}: {ea_id} 的“{dimension}”未关联实际调用 {api_id} 的具体步骤"
            )

    for line_number, ea_id, issue_ref in ea_issue_refs:
        if issue_ref not in issue_ids:
            errors.append(f"L{line_number}: {ea_id} 引用了不存在的 {issue_ref}")

    validated_auxiliary_refs = 0
    for line_number, row_id, ref in auxiliary_refs:
        parsed = parse_operation_ref(ref)
        if not parsed:
            errors.append(
                f"L{line_number}: {row_id} 中的接口引用必须独占一项并写成“API-xxx；METHOD /path”，多项用 <br> 分隔"
            )
            continue
        api_id, actual_signature = parsed
        operation = operations.get(api_id)
        if not operation:
            errors.append(f"L{line_number}: {row_id} 引用了未知 API ID：{api_id}")
            continue
        if actual_signature != operation.signature:
            errors.append(f"L{line_number}: {row_id} 的 {api_id} 签名与接口清单不一致")
            continue
        validated_auxiliary_refs += 1

    summary = {
        "api_operations": len(operations),
        "path_steps": step_rows,
        "validated_steps": len(steps),
        "ea_rows": len(ea_ids),
        "ea_analysis_units": sum(dispositions.values()),
        "ea_need_extension": dispositions["需扩展"],
        "common_paths": len(common_links),
        "auxiliary_api_refs": len(auxiliary_refs),
        "validated_auxiliary_refs": validated_auxiliary_refs,
        "errors": len(errors),
    }
    return errors, summary


def self_test() -> int:
    valid = """
| 接口 ID | 模块 | 接口名称 | Method | Path / operationName | 接口实现功能 | 需求功能及来源 | 使用用户 | 关联路径 | 状态或说明 |
|---|---|---|---|---|---|---|---|---|---|
| API-001 | 项目 | 创建项目 | POST | /projects | 创建项目 | 需求 1 | USER-ADMIN | COMMON-001 | READY |

### COMMON-001 项目创建
| 字段 | 内容 |
|---|---|
| 关联扩展分析/路径 | EA-001 → EXT-001 |
| 步骤编号 | 执行用户 | 业务动作 | 调用接口 |
|---|---|---|---|
| COMMON-001-S01 | USER-ADMIN | 创建项目 | API-001；POST /projects |

#### EXT-001 缺少项目名称
| 字段 | 内容 |
|---|---|
| 关联适用性分析 | EA-001 |
| 步骤编号 | 执行用户 | 业务动作 | 调用接口 |
|---|---|---|---|
| EXT-001-S01 | USER-ADMIN | 不传项目名称 | API-001；POST /projects |

| 分析 ID | 基准路径/业务对象 | 接口操作 | 字段约束 | 查询能力 | 访问控制 | 业务规则 | 执行语义 |
|---|---|---|---|---|---|---|---|
| EA-001 | COMMON-001 | API-001；POST /projects | 需扩展：name required → EXT-001-S01 | 不适用：创建接口没有查询参数 | 正常已覆盖：COMMON-001-S01 | 不适用：文档没有状态或关系能力 | 不适用：文档明确每次创建独立资源 |
"""
    invalid = valid.replace("API-001；POST /projects", "API-001；PUT /projects", 1)
    valid_errors, _ = validate_text(valid)
    invalid_errors, _ = validate_text(invalid)
    if valid_errors or not invalid_errors:
        print("self-test failed", file=sys.stderr)
        for error in valid_errors:
            print(error, file=sys.stderr)
        return 1
    print("self-test passed")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", nargs="?", type=Path, help="Markdown test plan")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.plan:
        parser.error("plan is required unless --self-test is used")
    errors, summary = validate_text(args.plan.read_text(encoding="utf-8"))
    print(
        "api_operations={api_operations} path_steps={path_steps} validated_steps={validated_steps} "
        "ea_rows={ea_rows} ea_analysis_units={ea_analysis_units} "
        "ea_need_extension={ea_need_extension} common_paths={common_paths} "
        "auxiliary_api_refs={auxiliary_api_refs} "
        "validated_auxiliary_refs={validated_auxiliary_refs} errors={errors}".format(**summary)
    )
    for error in errors:
        print(f"ERROR: {error}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
