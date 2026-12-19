"""Guard: every chemical word is caught (in Hindi, romanised and English), in replies and in warnings."""
import pytest

from paalaguard import strings
from paalaguard.guard import code_check, is_command, mentions_chemicals

WORDS = strings.get_list("chemical_words")
WARNING = [strings.get("adv_IRR_EVENING")]


def test_the_word_list_is_not_empty():
    assert len(WORDS) >= 5


@pytest.mark.parametrize("word", WORDS)
def test_each_chemical_word_is_caught_in_a_reply(word):
    assert mentions_chemicals(f"kal {word} daalun kya?")
    assert mentions_chemicals(word.upper())                          # case does not matter


@pytest.mark.parametrize("word", WORDS)
def test_a_warning_with_any_chemical_word_is_rejected(word):
    ok, reason = code_check(WARNING[0] + " " + word, WARNING)
    assert ok is False and reason == "chemical word"


def test_the_chosen_strings_pass_and_anything_else_fails():
    assert code_check(WARNING[0], WARNING) == (True, "ok")
    assert code_check("", WARNING)[0] is False
    assert code_check(WARNING[0] + " extra", WARNING) == (False, "text not from the chosen strings")


def test_commands_match_the_whole_message_only():
    stop = strings.get_list("cmd_stop")[0]
    assert is_command(f"  {stop} ", "cmd_stop")
    assert not is_command(f"please {stop} later", "cmd_stop")
