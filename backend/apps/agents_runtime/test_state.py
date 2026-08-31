from django.test import SimpleTestCase
from langgraph.graph import END, START, StateGraph

from .state import (
    AgentRunState,
    CatalogExportOutput,
    GetAnswerOutput,
    LoopContribution,
    VariableOutput,
    merge_node_outputs,
)


class MergeNodeOutputsReplaceTests(SimpleTestCase):
    """Default behavior: one value per label, replace on re-write. No DB —
    pure reducer logic."""

    def test_first_write_on_empty_state(self):
        # existing is None on the channel's very first update.
        out = VariableOutput(kind="custom_input", input_type="prompt_input", text="hi")
        merged = merge_node_outputs(None, {"User Question": out})
        self.assertEqual(merged, {"User Question": out})

    def test_second_write_to_same_label_replaces(self):
        first = VariableOutput(kind="custom_input", input_type="manual_entry", text="v1")
        second = VariableOutput(kind="custom_input", input_type="manual_entry", text="v2")
        state = merge_node_outputs(None, {"Var": first})
        state = merge_node_outputs(state, {"Var": second})
        self.assertEqual(state["Var"]["text"], "v2")

    def test_different_labels_coexist(self):
        a = CatalogExportOutput(kind="catalog_data", datasource_id=1, groups=["tables"], filtered=False, data={"tables": []})
        b = GetAnswerOutput(kind="get_answer", answer={"summary": "x"}, error="")
        state = merge_node_outputs(None, {"Catalog": a})
        state = merge_node_outputs(state, {"Answer": b})
        self.assertEqual(set(state), {"Catalog", "Answer"})
        self.assertEqual(state["Catalog"], a)
        self.assertEqual(state["Answer"], b)

    def test_does_not_mutate_existing_in_place(self):
        original = {"Var": VariableOutput(kind="custom_input", input_type="url", text="a")}
        merge_node_outputs(original, {"Other": VariableOutput(kind="custom_input", input_type="url", text="b")})
        # LangGraph may reuse the existing dict — the reducer must not touch it.
        self.assertEqual(set(original), {"Var"})


class MergeNodeOutputsAccumulateTests(SimpleTestCase):
    """A node nested inside a ForEach writes a LoopContribution per iteration;
    the reducer folds them into one LoopAccumulator keyed by index. This is the
    native replacement for the hand-built Incremental Variable machinery —
    proven for one nesting level."""

    def _contribution(self, index, text):
        return LoopContribution(
            kind="loop_contribution",
            index=index,
            value=VariableOutput(kind="custom_input", input_type="prompt_input", text=text),
        )

    def test_single_contribution_creates_accumulator(self):
        merged = merge_node_outputs(None, {"Per-item": self._contribution(0, "item-0")})
        acc = merged["Per-item"]
        self.assertEqual(acc["kind"], "loop_accumulator")
        self.assertEqual(acc["by_index"], {0: {"kind": "custom_input", "input_type": "prompt_input", "text": "item-0"}})

    def test_multiple_iterations_accumulate_by_index(self):
        state = merge_node_outputs(None, {"Per-item": self._contribution(0, "a")})
        state = merge_node_outputs(state, {"Per-item": self._contribution(1, "b")})
        state = merge_node_outputs(state, {"Per-item": self._contribution(2, "c")})
        acc = state["Per-item"]
        self.assertEqual(set(acc["by_index"]), {0, 1, 2})
        self.assertEqual(acc["by_index"][1]["text"], "b")

    def test_out_of_order_arrival_still_keys_correctly(self):
        # ForEach iterations run concurrently (Dix-huitième étape) and can
        # arrive in any order — the accumulator is index-keyed, not appended.
        state = merge_node_outputs(None, {"Per-item": self._contribution(2, "c")})
        state = merge_node_outputs(state, {"Per-item": self._contribution(0, "a")})
        acc = state["Per-item"]
        self.assertEqual(acc["by_index"][0]["text"], "a")
        self.assertEqual(acc["by_index"][2]["text"], "c")

    def test_same_index_rewritten_replaces_that_slot_only(self):
        state = merge_node_outputs(None, {"Per-item": self._contribution(0, "first")})
        state = merge_node_outputs(state, {"Per-item": self._contribution(1, "keep")})
        state = merge_node_outputs(state, {"Per-item": self._contribution(0, "second")})
        acc = state["Per-item"]
        self.assertEqual(acc["by_index"][0]["text"], "second")
        self.assertEqual(acc["by_index"][1]["text"], "keep")

    def test_accumulator_and_plain_output_coexist_under_different_labels(self):
        state = merge_node_outputs(None, {"Loop Node": self._contribution(0, "looped")})
        plain = GetAnswerOutput(kind="get_answer", answer={"ok": True}, error="")
        state = merge_node_outputs(state, {"Top Level": plain})
        self.assertEqual(state["Loop Node"]["kind"], "loop_accumulator")
        self.assertEqual(state["Top Level"], plain)


class AgentRunStateIsWiredToItsOwnReducerTests(SimpleTestCase):
    """Regression guard: testing `merge_node_outputs` standalone, or through
    a hand-inlined test-only TypedDict, never exercises the *real*
    `AgentRunState` class compiled into an actual `StateGraph`. `Annotated`
    evaluates its metadata immediately at class-body execution time; a typo
    there (a string literal instead of the real function) silently degrades
    the whole channel to plain "last write wins", with no error anywhere.
    This test compiles `AgentRunState` itself, the only way to actually
    prove the wiring, not just the function in isolation."""

    def test_multiple_nodes_writing_to_node_outputs_all_survive(self):
        def node_a(state: AgentRunState) -> dict:
            return {"node_outputs": {"A": VariableOutput(kind="custom_input", input_type="manual_entry", text="a")}}

        def node_b(state: AgentRunState) -> dict:
            return {"node_outputs": {"B": VariableOutput(kind="custom_input", input_type="manual_entry", text="b")}}

        graph = StateGraph(AgentRunState)
        graph.add_node("a", node_a)
        graph.add_node("b", node_b)
        graph.add_edge(START, "a")
        graph.add_edge("a", "b")
        graph.add_edge("b", END)
        final_state = graph.compile().invoke({"node_outputs": {}, "trigger": {"session_id": 1, "message_id": 1}, "loop_stack": []})

        # If AgentRunState's node_outputs weren't really wired to
        # merge_node_outputs, node_b's return would replace the whole dict
        # and "A" would silently vanish here.
        self.assertEqual(set(final_state["node_outputs"]), {"A", "B"})
