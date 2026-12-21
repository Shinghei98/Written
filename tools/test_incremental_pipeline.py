"""Concurrent inference tests. Synthetic inputs and a blocked model transport."""
from contextlib import redirect_stdout
from io import StringIO
import direct_claims
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import incremental_sol as inc
import run_sol_analysis as sol
from test_direct_pooling import direct


def card(i, source=None):
    return dict(id=f"T{i:05}",stable_id=f"e{i}",source=source or ("steam" if i%2 else "amazon"),
                action="saved",date="2025-01-01",event=None,context=f"Episode {i}")


class Pipeline(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(redirect_stdout(StringIO()))
        self.transport = self.enterContext(patch.object(sol,"_codex",
            side_effect=AssertionError("Unexpected model request")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline only")))
        self.s = self.session()

    def session(self):
        return inc.Session(self.base/"local",b"synthetic-private-key")

    def test_authentication_digest_does_not_repartition_current_evidence(self):
        c = dict(card(1,"photos"),photo=True)
        d = dict(c,upload_sha256="b"*64)
        self.assertNotEqual(inc.identity(c),inc.identity(d))
        for left,right in ((c,d),((inc.identity(c),c),(inc.identity(d),d))):
            self.assertEqual(sol._packet_size(left),sol._packet_size(right))
            limit = sol._packet_size(left)*2
            self.assertEqual(list(sol._chunks([left,right],characters=limit)),[[left,right]])

    def test_same_prompt_different_photos_cannot_share_local_readings(self):
        def job(i):
            c = dict(card(i,"photos"),context="Studio",image_sha256=str(i)*64)
            return direct_claims.investigation([c])
        a,b = job(1),job(2)
        self.assertEqual(sol._request_key(a),sol._request_key(b))
        self.transport.side_effect = [dict(findings=[direct("topic","Crafts",1)[1]]), dict(findings=[])]
        for item, expected in ((a,1),(b,0),(a,1),(b,0)):
            self.assertEqual(len(self.s.read(item,self.base,None)["items"]), expected)
        self.assertEqual(self.transport.call_count,2)

    def test_invalid_envelope_cannot_split_or_publish_a_preview(self):
        rows = [card(n) for n in range(12)]
        job = direct_claims.investigation(rows)
        self.transport.side_effect = [dict(claims=[])]
        with self.assertRaisesRegex(sol.RequestExhausted,"invalid-envelope"):
            self.s.read(job,self.base,None)
        self.assertEqual(self.transport.call_count,1)
        self.assertFalse(list(self.base.glob("split-*")))

    def test_request_is_prepared_once_but_evidence_is_rechecked_on_return(self):
        job = direct_claims.investigation([card(1), card(2)])
        self.transport.side_effect = [dict(findings=[direct("topic", "Clay", 1)[1]])]
        with (patch.object(sol, "_request_key", wraps=sol._request_key) as prepare,
              self.assertRaisesRegex(sol.AnalysisError, "changed-investigation-evidence")):
            self.s.read(job, self.base, job.cards.reverse)
        prepare.assert_called_once_with(job)
        self.transport.assert_called_once()
        self.assertFalse(list(self.s.root.glob("*.json")))

    def test_valid_row_reuses_exact_binding_after_a_neighbor_is_rejected(self):
        rows = [card(1)]
        job = direct_claims.investigation(rows)
        invalid = direct("topic", "Design", 1)[1]
        invalid["evidence"][0]["ids"] = [2]
        self.transport.side_effect = [dict(findings=[invalid, direct("topic","Ceramics",1)[1]])]
        first = self.s.read(job,self.base,None)
        self.assertEqual(first["rejected"], {"unknown-id":1})
        self.assertEqual(first["items"][0]["slot"], 2)
        self.assertEqual(first,self.s.read(job,self.base,None))
        other = self.base/"another-run"
        other.mkdir()
        second = self.session()
        self.assertEqual(first,second.read(job,other,None))
        self.assertEqual(self.transport.call_count, 1)
