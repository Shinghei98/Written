"""No imports, secrets, or model connections."""
from types import SimpleNamespace
from unittest import TestCase
from credited_replay import literal,proposals


class Checks(TestCase):
    def setUp(self):
        self.rows=[dict(music=dict(title="Green Harbor",artist="Night Ferns"))]
        self.record=dict(b="focus",s="Night Ferns’ Green Harbor",f="work",r="interest",
                         e=[1],c="",i=7)

    def test_complete_credit_on_single_row(self):
        self.assertEqual(literal(self.record,self.rows),(1,"artist","Green Harbor"))
        for change in (dict(b="exposure"),dict(r="habit"),dict(f="concept"),
                       dict(s="Ferns’ Green Harbor"),dict(s="Night Ferns’ Green"),
                       dict(c="already supplied")):
            self.assertIsNone(literal(dict(self.record,**change),self.rows))
        self.assertIsNone(literal(dict(self.record,e=[1,2]),
                          [dict(music=dict(artist="Night Ferns")),dict(music=dict(title="Green Harbor"))]))

    def test_cannot_displace_a_later_admitted_proposition(self):
        original=dict(subject=self.record["s"],form="work",relation="interest")
        plan=SimpleNamespace(_claims={9:original},exclusions={7:"focus clue absent from cited observations"})
        initial=SimpleNamespace(_plan=plan,_state=SimpleNamespace(cards=self.rows))
        self.assertEqual(proposals(initial,[self.record]),{})
        self.assertFalse(self.record["c"])
        plan._claims.clear()
        self.assertEqual(proposals(initial,[self.record]),{7:(1,"artist")})
