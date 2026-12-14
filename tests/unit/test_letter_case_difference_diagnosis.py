"""A text that differs only in letter case is diagnosed as such, and the
generation rules say to compare displayed text case-insensitively.
"""

from __future__ import annotations


def test_a_case_only_difference_is_diagnosed():
    from core.failure_diagnosis import diagnose
    d = diagnose("AssertionError: Expected heading 'Order History' in 'ORDER HISTORY'")
    assert d.label == "letter case" and "casefold" in d.remedy
    assert diagnose("AssertionError: Expected heading 'Order History' in 'Settings'").label != "letter case"
    assert diagnose("assert 2 == 1").label == "count assertion", "other readings unchanged"
    # #737's raise-defect: the comparison already ignored case - pytest printed each
    # text and its casefold, which match apart from case - so case is not why
    # it failed.
    msg = ("AssertionError: Expected heading 'APIs List for practise (window)', got "
           "'APIS LIST FOR PRACTICE'\nassert 'apis list for practise (window)' in "
           "'apis list for practice'\n +  where 'apis list for practise (window)' = "
           "<built-in method casefold of str object at 0x7f>()\n +    where <built-in method "
           "casefold of str object at 0x7f> = 'APIs List for practise (window)'.casefold\n"
           " +  and   'apis list for practice' = <built-in method casefold of str object at "
           "0x7e>()\n +    where <built-in method casefold of str object at 0x7e> = "
           "'APIS LIST FOR PRACTICE'.casefold")
    assert diagnose(msg).label != "letter case"
    # ...but one side lowered alone still lets case be the cause
    one_side = ("AssertionError\nassert 'order history' in 'ORDER HISTORY'\n"
                " +  where 'order history' = 'Order History'.lower")
    assert diagnose(one_side).label == "letter case"


def test_the_generation_rules_say_to_compare_displayed_text_case_insensitively():
    import agents.agent2_coder as a2
    text = (a2.PROMPTS_DIR / "agent2_coder_generate.md").read_text(encoding="utf-8")
    assert "letter case" in text and "casefold" in text
