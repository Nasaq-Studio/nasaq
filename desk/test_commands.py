from django.test import SimpleTestCase

from . import commands


class CommandTests(SimpleTestCase):
    def kind(self, text):
        found = [
            name
            for name, matched in (
                ("status", commands.is_status(text)),
                ("memory", commands.note_in(text) is not None),
                ("draft", commands.is_draft(text)),
            )
            if matched
        ]
        self.assertLessEqual(len(found), 1, text)
        return found[0] if found else "chat"

    def check(self, kind, *phrases):
        for text in phrases:
            with self.subTest(text=text):
                self.assertEqual(self.kind(text), kind)

    def test_status(self):
        self.check(
            "status",
            "بتعمل ايه",
            "بتعمل إيه؟",
            "إنت بتعمل إيه دلوقتي؟",
            "يا نَسَق، بتعمل إيه النهارده؟",
            "شغال على إيه؟",
            "ماذا تفعل الآن؟",
            "حالة العمل",
            "What are you doing?",
            "What’s your status?",
        )

    def test_drafts(self):
        self.check(
            "draft",
            "اكتب مسودة اختبارات",
            "اكتب لي مسودة اختبارات",
            "اكتبلي مسودة اختبارات",
            "جهّز مسودة دليل",
            "اعملي مسودة دليل",
            "لو سمحت اعمل لي مسودة دليل",
            "عايزك تكتب لي مسودة دليل",
            "عايز مسودة لدليل التثبيت",
            "اكتب مسودة: دليل",
            "Draft a test plan",
        )

    def test_notes_keep_the_original_spelling(self):
        for text, note in {
            "افتكر إن الموقع اسمه Moon": "الموقع اسمه Moon",
            "إفتكر الإصدار الأوّل.": "الإصدار الأوّل",
            "تذكّر أنّ اللغة عربية": "اللغة عربية",
            "تذكر: النظام Ubuntu": "النظام Ubuntu",
            "احفظ إن الموقع اسمه Moon": "الموقع اسمه Moon",
            "سجّل ملاحظة: الإصدار 2.1": "الإصدار 2.1",
            "متنساش إن التسليم الخميس": "التسليم الخميس",
            "Remember that the site is Moon.": "the site is Moon",
        }.items():
            with self.subTest(text=text):
                self.assertEqual(commands.note_in(text), note)

    def test_ordinary_conversation(self):
        self.check(
            "chat",
            "تذكر اسم الموقع؟",
            "افتكر إحنا قلنا إيه؟",
            "Remember the site name?",
            "فاكر اسم الموقع؟",
            "احفظ الملف فين؟",
            "إزاي أسجل دخول",
            "سجل الدخول مش شغال",
            "كتب مسودة وبعتها",
            "إيه رأيك في المسودة اللي فاتت؟",
            "بتعمل إيه لو السيرفر وقع؟",
            "",
        )
