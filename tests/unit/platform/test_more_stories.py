"""The menu's "more stories": the stored set beyond the spoken brief, best first."""

from app.api.routes import more_stories


def test_more_stories_skips_the_brief_and_keeps_rank_order():
    story_set = {
        "stories": [
            {"story_ref": "c", "rank": 3, "headline": "C", "urls": ["https://c"], "relevance": 0.4},
            {"story_ref": "a", "rank": 1, "headline": "A", "in_brief": True},
            {"story_ref": "b", "rank": 2, "headline": "B", "summary": "about b", "beat": "ai"},
        ]
    }
    out = more_stories(story_set)
    assert [s["story_ref"] for s in out] == ["b", "c"]
    assert out[0] == {
        "story_ref": "b",
        "rank": 2,
        "headline": "B",
        "summary": "about b",
        "beat": "ai",
        "url": None,
        "relevance": None,
    }
    assert out[1]["url"] == "https://c"


def test_more_stories_without_a_stored_set():
    assert more_stories(None) == []
    assert more_stories({}) == []
    assert more_stories("not json") == []
