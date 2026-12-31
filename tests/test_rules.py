"""JobFriend must recommend what JobAlerter would. The real script is run in Node and compared, title by title."""
import itertools
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from jobfriend import rules
from jobfriend.store import UserError

FIXTURE = Path(__file__).parent / "fixtures/job_alerter"
REAL = Path(os.environ.get("JOB_ALERTER_HOME") or Path(__file__).resolve().parents[2] / "job_alerter")
RUN = """const fs=require('fs'),vm=require('vm');const [d,t]=process.argv.slice(1);const c=vm.createContext({});
for(const f of ['getJobMetadata.gs','applyGrcJobsFilter.gs'])vm.runInContext(fs.readFileSync(d+'/'+f,'utf8'),c);
c.T=JSON.parse(fs.readFileSync(t,'utf8'));
process.stdout.write(vm.runInContext(`JSON.stringify(T.map(t=>{const m=getJobMetadata(t),g=getFirstMatchedGrcGroup(t),out=hasAnyKeyword(t,GRC_OUT_KEYWORDS);
return [m.resume,m.family,m.score,m.priority,m.family==='DEFAULT'&&g&&!out?GRC_RESUME_BY_GROUP[g]:m.resume]}))`,c))"""


def corpus(r: rules.Rules, folder: Path) -> list[str]:
    words = [w for x in r.rules for w in [*x.any_, *x.not_, *itertools.chain(*x.all_)]] + [w for g in r.grc_groups.values() for w in g] + r.grc_out
    words = list(dict.fromkeys(words))
    out = [f.format(w) for w in words for f in ("{}", "{}s", "Senior {} Manager", "x{}y", "Head of {}/Delivery", "({}) Lead - Sydney", "{}ing", "Pre{} Officer")]
    out += [w.replace(" ", "-").upper() for w in words] + [w.replace(" ", "  ") for w in words] + [f"{a} {b}" for a, b in itertools.product(words, words)]
    tests = folder / "tests/job-alerter.test.js"
    if tests.exists():                                    # titles JobAlerter's own tests use
        out += [a or b for a, b in re.findall(r"'([^'\n]{3,80})'|\"([^\"\n]{3,80})\"", tests.read_text("utf-8"))]
    return [*out, "", "Retail Operations Manager", "Maintenance Planner", "Senior Project Manager | Acme", "Café IT Business Partner"]


def compare(folder: Path, tmp: Path) -> int:
    r = rules.read(folder)
    titles = corpus(r, folder)
    f = tmp / "titles.json"
    f.write_text(json.dumps(titles), "utf-8")
    js = json.loads(subprocess.run(["node", "-e", RUN, r.source, str(f)], capture_output=True, text=True, check=True, encoding="utf-8").stdout)
    wrong = []
    for t, (resume, family, score, priority, grc) in zip(titles, js, strict=True):
        a, b = rules.suggest(r, t, "PM"), rules.suggest(r, t)
        if (a.resume_name, a.family, a.score, a.priority, b.resume_name) != (resume, family, score, priority, grc):
            wrong.append((t, resume, a.resume_name, grc, b.resume_name))
    assert not wrong, wrong[:5]
    return len(titles)


needs_node = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")


@needs_node
def test_same_answers_as_the_script(tmp_path):
    assert compare(FIXTURE, tmp_path) > 200


@needs_node
def test_same_answers_as_your_own_job_alerter(tmp_path):
    if not REAL.is_dir():
        pytest.skip("No job_alerter folder beside this one. Set JOB_ALERTER_HOME to check it.")
    try:
        rules.read(REAL)
    except UserError as e:
        pytest.skip(str(e))
    print(f"\nCompared {compare(REAL, tmp_path)} titles with {REAL}")


def test_reasons_and_feeds():
    r = rules.read(FIXTURE)
    assert '"ai"' in rules.suggest(r, "AI Delivery Lead").reason and rules.suggest(r, "Retail Lead").family == "DEFAULT"
    assert rules.suggest(r, "AML Manager").resume_name == "AML" and rules.suggest(r, "AML Manager", "PM").family == "DEFAULT"
    assert rules.suggest(r, "AML Sales Manager").family == "DEFAULT"


def test_changed_tables_are_read_again_and_changed_logic_is_refused(store, tmp_path):
    d = tmp_path / "ja"
    shutil.copytree(FIXTURE, d)
    rules.connect(store, d)
    f = d / "src/getJobMetadata.gs"
    f.write_text(f.read_text("utf-8").replace('"cps 230"', '"cps 230", "resilience"'), "utf-8")
    assert rules.suggest(rules.load(store), "Resilience Lead").family == "RISK"
    good = f.read_text("utf-8")
    f.write_text(good.replace('+ "s?(', '+ "(es)?('), "utf-8")
    with pytest.raises(UserError, match="matching code has changed"):
        rules.load(store)
    f.write_text(good.replace("JOB_RULES", "OLD"), "utf-8")
    with pytest.raises(UserError, match="repair/alerts-and-matching"):
        rules.load(store)
    shutil.rmtree(d)
    assert rules.suggest(rules.load(store), "Resilience Lead").family == "RISK", "the last good copy still works when the folder is away"


def test_tables_are_data_never_code(tmp_path):
    d = tmp_path / "ja"
    shutil.copytree(FIXTURE, d)
    f = d / "src/getJobMetadata.gs"
    f.write_text(f.read_text("utf-8").replace("score: 90", "score: (() => 90)()"), "utf-8")
    with pytest.raises(UserError, match="can't read"):
        rules.read(d)
