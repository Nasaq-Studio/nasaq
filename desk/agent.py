"""Deterministic offline drafting. Inputs are quoted data, never executable instructions."""

from .models import Brief

PLANS = {
    Brief.Service.DOCS: (
        "تحديد المتطلبات وإصدارات الحزم وأنظمة التشغيل المقصودة.",
        "كتابة خطوات التثبيت وأمر بسيط للتحقق من نجاحها.",
        "اقتراح تجربة في بيئة نظيفة وتوثيق النتائج عند توافر دليل تشغيل.",
    ),
    Brief.Service.TESTS: (
        "ربط كل متطلب بحالة اختبار ونتيجة متوقعة قابلة للقياس.",
        "تغطية المسار الأساسي والمدخلات الناقصة والحالات الحدّية.",
        "تجهيز سجل يفصل المتوقع عن الفعلي ويربط الإخفاق بدليل.",
    ),
}
QUESTIONS = {
    Brief.Service.DOCS: "ما الإصدارات وبيئات التشغيل التي ينبغي أن يغطيها الدليل؟",
    Brief.Service.TESTS: "ما السلوك المتوقع عند إدخال بيانات غير صالحة؟",
}


def compose(brief, facts):
    """Return a proposal body. The identity disclosure is applied outside editable text."""
    excerpt = " ".join(brief.body.split())
    if len(excerpt) > 420:
        excerpt = excerpt[:419] + "…"
    plan = "\n".join(f"{i}. {item}" for i, item in enumerate(PLANS[brief.service], 1))
    parts = [
        f"بحسب الطلب الوارد «{excerpt}»",
        f"أقترح العمل وفق الخطوات التالية\n{plan}",
    ]
    if facts:
        parts.append(
            "معلومات المشروع المعتمدة\n" + "\n".join(f"• {f.body}" for f in facts)
        )
    parts.append("للتأكد قبل البدء، " + QUESTIONS[brief.service])
    parts.append("يُحدّد النطاق النهائي والموعد والتكلفة بعد مراجعة المشغّل.")
    return "\n\n".join(parts)
