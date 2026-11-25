#!/usr/bin/env python3
"""Regression checks for contract-neutral Chinese fiction style signals."""
from __future__ import annotations
from chapter_audit import audit

def require(condition: bool, message: object='self-test assertion failed') -> None:
    if not condition:
        raise AssertionError(message)

def main() -> int:
    violating = '他停住。\n掌簿官翻開帳本—倉裡只剩兩袋米。\n他要查清糧袋、鹽包、箭簇的去向。\n真正的勇氣從來不是不怕，而是知道害怕仍然前進。\n'
    failed = audit(violating, None, None)
    counts = failed['style_signals']['violation_counts']
    require(not failed['style_signals']['clear'], 'assertion failed at line 23')
    require(counts['em_dash'] >= 1, 'assertion failed at line 24')
    require(counts['short_sentence'] >= 1, 'assertion failed at line 25')
    require(counts['three_part_structure'] >= 1, 'assertion failed at line 26')
    require(counts['quotable_line'] >= 1, 'assertion failed at line 27')
    clean = '掌簿官在門口停下腳步，把濕透的斗篷掛上木鉤後，才翻開桌邊那本沾灰的糧冊。\n他沿著日期逐筆核對領糧人姓名，帳上的缺口很快指向昨夜換班時沒有簽名的守衛。\n'
    passed = audit(clean, None, None)
    require(passed['style_signals']['clear'], passed['style_signals']['violations'])
    require(passed['style_signals']['policy_scope'] == 'advisory_unless_project_contract_adopts_rule')
    print('PASS: four contract-neutral style signals are detected without imposing a global policy')
    return 0
if __name__ == '__main__':
    raise SystemExit(main())
