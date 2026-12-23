import os

import pytest

from jobfriend import answers, demo, library
from jobfriend.service import Service
from jobfriend.store import Store

os.environ["GRADIO_ANALYTICS_ENABLED"] = "False"


def no_pdf(_):
    return None


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "home")


@pytest.fixture
def svc(store):
    """Fictional person, two résumés, confirmed facts, two saved answers. PDF conversion is off so tests are quick."""
    s = Service(store, pdf=no_pdf)
    store.save_profile(demo.PROFILE)
    for name, d, label, use in demo.RESUMES:
        library.import_resume(store, name, demo.resume(d), label, use)
    library.confirm(store, [e.evidence_id for e in store.evidence()])
    for q, v, r in demo.ANSWERS:
        answers.remember(store, q, v, reuse=r)
    return s


@pytest.fixture
def jobs(svc):
    ids = [i for i, _ in svc.add_text(demo.ADS)]
    svc.prepare_batch(ids)
    return dict(zip(("erp", "ai", "gov", "retail"), ids))


REPLIES = {"relocate": "Yes, for the right role", "salary": "$175,000"}


def finish(svc, i):
    """Do what a person does before approving."""
    svc.accept_all(i)
    for a in svc.pack(i).answers:
        if a.state != "ready":
            svc.answer(a.question, a.value or next((v for k, v in REPLIES.items() if k in a.question), "12"), a.options, [i])
    return i


@pytest.fixture
def approved(svc, jobs):
    svc.approve(finish(svc, jobs["ai"]))
    svc.set_active(jobs["ai"])
    return jobs["ai"]
