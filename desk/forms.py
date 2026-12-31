from django import forms

from .models import Brief, Fact, Project


class ProjectForm(forms.Form):
    name = forms.CharField(label="اسم المشروع", max_length=100)


class BriefForm(forms.Form):
    project = forms.ModelChoiceField(
        label="المشروع",
        queryset=Project.objects.order_by("name"),
        empty_label="اختر مشروعًا",
    )
    reference = forms.CharField(
        label="مرجع الطلب",
        max_length=100,
        help_text="استخدم معرّف المصدر نفسه في كل مرة لمنع تكرار الطلب.",
    )
    service = forms.ChoiceField(label="الخدمة", choices=Brief.Service.choices)
    body = forms.CharField(
        label="نص الطلب",
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 6, "placeholder": "ما المطلوب تسليمه؟"}),
    )


class FactForm(forms.ModelForm):
    class Meta:
        model = Fact
        fields = ("body", "source")
        labels = {"body": "معلومة موثّقة", "source": "مصدر المعلومة"}
        widgets = {"body": forms.Textarea(attrs={"rows": 3})}


class ReviewForm(forms.Form):
    draft_id = forms.IntegerField(required=False, min_value=1)
    action = forms.ChoiceField(
        choices=[(v, v) for v in ("edit", "accept", "reject", "refresh")]
    )
    text = forms.CharField(required=False, max_length=6000)
