"""Offline validation must never silently upgrade a tentative attachment."""
from unittest import TestCase

from breadth_validation import playback_cue


class Playback(TestCase):
    def setUp(self):
        self.item=dict(r="experience",v="work episode|@artist/title|8",e=[1])
        self.row=dict(context="Recording",music=dict(title="North Trail",artist="Fog Harbor"),
                      music_activity=dict(plays=8,skips=7))

    def test_typed_counts_only(self):
        self.assertEqual(playback_cue(self.item,[self.row]),(1,8))
        for invalid in (dict(plays=4,skips=8),dict(skips=8),dict(plays="8"),
                        dict(plays=True),dict(plays=-8),dict(plays=0)):
            self.assertIsNone(playback_cue(self.item,[dict(self.row,music_activity=invalid)]))
        self.assertIsNone(playback_cue(self.item,[dict(self.row,context="Action only")]))
        self.assertIsNone(playback_cue(self.item,[dict(self.row,music=dict(title="North Trail"))]))

    def test_no_aggregation_forwarding_or_promotion(self):
        n=dict(self.row,music_activity={"plays":4})
        self.assertIsNone(playback_cue(dict(self.item,e=[1,2]),[n,n]))
        self.assertIsNone(playback_cue(dict(self.item,e=[1,2]),[n,self.row]))
        for relation in ("habit","preference","following","interest","context"):
            self.assertIsNone(playback_cue(dict(self.item,r=relation),[self.row]))
        for v in ("work episode|North Trail|8","activity episode|@title|8",
                  "work episode|@genre|8","work episode|@title|7","work focus|@title|8",
                  "work new-process|@title|8","work episode|@title|8|extra"):
            self.assertIsNone(playback_cue(dict(self.item,v=v),[self.row]))
