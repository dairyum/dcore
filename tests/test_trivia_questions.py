import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from cogs.trivia_drop import generate_trivia_set
from tools.nft_actions import NFTActionError


class Response:
    def __init__(self, body):
        self.body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def raise_for_status(self):
        pass

    async def json(self):
        return self.body


class TriviaQuestionTests(unittest.IsolatedAsyncioTestCase):
    def fixtures(self, body, category=22):
        session = SimpleNamespace(get=Mock(return_value=Response(body)))
        context = SimpleNamespace(__aenter__=AsyncMock(return_value=session), __aexit__=AsyncMock(return_value=False))
        # Special methods are resolved on the class for async context managers.
        class SessionContext:
            async def __aenter__(self): return session
            async def __aexit__(self, *args): return False
        patches = [patch('cogs.trivia_drop.aiohttp.ClientSession', return_value=SessionContext()),
                   patch('cogs.trivia_drop._opentdb_get_token', AsyncMock(return_value='offline-token')),
                   patch('cogs.trivia_drop._opentdb_match_category', AsyncMock(return_value=category)),
                   patch('cogs.trivia_drop._OPENTDB_RATE_LIMIT_SECONDS', 0)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        return session

    async def test_batch_uses_requested_category_difficulty_and_rounds(self):
        raw = {'question': 'Which%20word%3F', 'correct_answer': 'Ni%C3%B1o',
               'incorrect_answers': ['Uno', 'Dos', 'Tres'], 'category': 'Geography', 'difficulty': 'medium'}
        session = self.fixtures({'response_code': 0, 'results': [raw]})
        result = await generate_trivia_set('Geography', 'medium', 1)
        parameters = session.get.call_args.kwargs['params']
        self.assertEqual((parameters['category'], parameters['difficulty'], parameters['amount']), (22, 'medium', 1))
        self.assertEqual(result[0]['options'][result[0]['correct_index']], 'Niño')
        self.assertIn('CC BY-SA', result[0]['source'])

    async def test_unknown_category_is_not_silently_replaced(self):
        session = self.fixtures({'response_code': 0, 'results': []}, category=None)
        with self.assertRaises(NFTActionError):
            await generate_trivia_set('Unknown category', 'easy', 2)
        session.get.assert_not_called()

    async def test_duplicate_questions_are_rejected_before_funding(self):
        raw = {'question': 'Same', 'correct_answer': 'A', 'incorrect_answers': ['B', 'C', 'D'],
               'category': 'Geography', 'difficulty': 'easy'}
        self.fixtures({'response_code': 0, 'results': [raw, raw]})
        with self.assertRaisesRegex(NFTActionError, 'repeated'):
            await generate_trivia_set('Geography', 'easy', 2)
