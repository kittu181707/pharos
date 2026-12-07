import json

import pytest

from pharos import blind_eval


def test_independent_directory_scores_action_and_freezes_result(tmp_path, monkeypatch):
    scenario = tmp_path / 'holdout' / 'line-with-slack'
    scenario.mkdir(parents=True)
    labels = {'id': 'line-with-slack', 'kind': 'assess_delivery_risk', 'package': 'test-only',
              'expected': {'line_actions': {'A': 'keep_order', 'B': 'confirm_date'}}}
    (scenario / 'labels.json').write_text(json.dumps(labels))
    request = {'po_lines': [{'line_id': key, 'baseline': {'week': wk, 'source': 'fixture PO'}} for key, wk in [('A', 4), ('B', 8)]],
               'post_handoff_weeks': {'value': 1, 'source': 'fixture schedule'}}
    (scenario / 'request.json').write_text(json.dumps(request))
    monkeypatch.setattr(blind_eval, 'RESULTS', tmp_path / 'out')
    argv = ['--dataset', str(scenario.parent), '--label', 'test-only']
    assert blind_eval.main(argv) == 0
    out = blind_eval.RESULTS / 'blind-test-only.json'
    first = out.read_bytes()
    report = json.loads(first)
    assert report['totals']['items_ok'] == 2 and len(report['dataset_sha256']) == 64
    assert blind_eval.main(argv) == 2 and out.read_bytes() == first
    (scenario / 'request.json').unlink()
    failed = blind_eval.run('broken-input', scenario.parent)
    assert failed['totals'] == {'scenarios': 1, 'scenarios_ok': 0, 'items': 2, 'items_ok': 0}
    assert failed['dataset_sha256'] != report['dataset_sha256']


def test_empty_holdout_never_scores_as_passing(tmp_path):
    with pytest.raises(ValueError, match='No labeled'):
        blind_eval.run('unused', tmp_path)
