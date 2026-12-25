// SPDX-License-Identifier: GPL-3.0-or-later
//! The cases of `presentation.jsonl`, which `profiles/tests/test_rust_context.py` also checks
//! against the Python metadata helpers.
mod case;

use case::Case;

#[test]
fn every_case_has_its_shared_result() {
    let mut cases = include_str!("presentation.jsonl").lines().map(Case::parse);
    let defaults = cases.next().expect("a line of defaults");
    let accounts = defaults.get("accounts").expect("default accounts");
    let mut count = 0;
    for case in cases {
        let name = case.get("case").expect("a description");
        let accounts = case.get("accounts").unwrap_or(accounts);
        let presentation = case.presentation(accounts).ok();
        let prompt = presentation.as_ref().map(|value| value.prompt());
        assert_eq!(prompt.as_deref(), case.get("prompt"), "{name}");
        if let Some(json) = case.get("json") {
            assert_eq!(presentation.expect(name).json(), json, "{name}");
        }
        count += 1;
    }
    assert!(count > 100, "only {count} cases");
}
