import unittest

from modules.assistant.src.nightingale.patch_alert_frontend import add_inspection_cards


class WelcomeCardsTests(unittest.TestCase):
    def test_only_two_presets_preserve_native_sender(self):
        source = ('welcome_cards:{overview:{}};' * 10 +
                  'cards=[{key:`create_alert`,icon:CDe,colorClassName:`text-orange-600`}];nativeSender()')
        result = add_inspection_cards(source)
        for minutes in (10, 15):
            self.assertEqual(result.count(f'key:`sre_a3_{minutes}`'), 1)
            self.assertEqual(result.count(f'"title":"{minutes} 分钟巡检"'), 10)
            self.assertEqual(result.count(f'last_minutes\\":{minutes}}}'), 10)
        self.assertEqual(result.count("synthetic-a3-1024"), 20)
        self.assertTrue(result.endswith("];nativeSender()"))
        with self.assertRaises(ValueError):
            add_inspection_cards(result)
        with self.assertRaises(ValueError):
            add_inspection_cards("different upstream")
