import unittest

from polyglav.steps import (
    StepCounts, bucket_for, category_for_part, render_steps,
    summarize_parts, turn_step_counts,
)


class TestSteps(unittest.TestCase):

    def test_bucket_mapping(self):
        self.assertEqual(bucket_for('exec'), 'commands')
        self.assertEqual(bucket_for('write'), 'edits')
        self.assertEqual(bucket_for('read'), 'reads')
        self.assertEqual(bucket_for('search'), 'searches')
        self.assertEqual(bucket_for('catalog'), 'tools')
        self.assertEqual(bucket_for('call'), '')
        self.assertEqual(bucket_for('delegate'), '')
        self.assertEqual(bucket_for('ask'), '')

    def test_render_order_and_plural(self):
        counts = {'tools': 2, 'commands': 1, 'reads': 3, 'edits': 1}
        self.assertEqual(
            render_steps(counts),
            '1 command, 1 edit, 3 reads, 2 tools')

    def test_thoughts_render_last(self):
        counts = {'commands': 1, 'thoughts': 10}
        self.assertEqual(render_steps(counts), '1 command, 10 thoughts')
        counts = {'thoughts': 1}
        self.assertEqual(render_steps(counts), '1 thought')

    def test_summarize_parts_counts_thoughts(self):
        parts = [
            {'type': 'thinking', 'text': 'a'},
            {'type': 'thinking', 'text': 'b'},
            {'type': 'tool', 'category': 'read'},
        ]
        self.assertEqual(
            summarize_parts(parts), {'thoughts': 2, 'reads': 1})

    def test_step_counts_merge(self):
        first = StepCounts()
        first.add('exec')
        first.add('exec')
        second = StepCounts()
        second.add('search')
        first.merge(second)
        self.assertEqual(first.to_dict(), {'commands': 2, 'searches': 1})

    def test_category_for_part_uses_stored_then_name(self):
        self.assertEqual(
            category_for_part({'category': 'exec', 'name': 'file_read'}),
            'exec')
        self.assertEqual(
            category_for_part({'name': 'file_read'}), 'read')
        self.assertEqual(
            category_for_part({'name': 'unknown_tool'}), 'tool')

    def test_summarize_parts_skips_separators(self):
        parts = [
            {'type': 'tool', 'category': 'exec'},
            {'type': 'tool', 'category': 'read'},
            {'type': 'tool', 'category': 'call'},
            {'type': 'tool', 'name': 'ask'},
            {'type': 'text', 'text': 'answer'},
        ]
        self.assertEqual(
            summarize_parts(parts), {'commands': 1, 'reads': 1})

    def test_turn_step_counts_prefers_stored(self):
        turn = {'steps': {'commands': 4}, 'parts': [
            {'type': 'tool', 'category': 'exec'}]}
        self.assertEqual(turn_step_counts(turn), {'commands': 4})
        self.assertEqual(
            turn_step_counts({'parts': [
                {'type': 'tool', 'category': 'write'}]}),
            {'edits': 1})

    def test_empty_stored_steps_do_not_fall_back_to_parts(self):
        turn = {'steps': {}, 'parts': [
            {'type': 'tool', 'category': 'exec'}]}
        self.assertEqual(turn_step_counts(turn), {})


if __name__ == '__main__':
    unittest.main()
