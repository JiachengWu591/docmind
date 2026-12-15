"""What a vision model wrote is always told apart from the words of the document."""

from app.passages import AI_LABEL, passage


def test_only_the_description_is_labelled_as_generated() -> None:
    text = passage("3 决策树", "图 1 一棵树\n根 叶", "图里有一个根和两片叶子。\n箭头向下。")
    original, generated = text.split(AI_LABEL)
    assert original == "3 决策树\n图 1 一棵树\n根 叶\n"
    assert generated == "\n图里有一个根和两片叶子。\n箭头向下。"
    assert "AI 生成" in AI_LABEL


def test_without_a_description_there_is_no_label() -> None:
    assert passage("3 决策树", "图 1 一棵树", None) == "3 决策树\n图 1 一棵树"
    assert passage(None, "正文", None) == "正文"


def test_a_picture_without_words() -> None:
    assert passage(None, "", "两片叶子。") == f"{AI_LABEL}\n两片叶子。"
