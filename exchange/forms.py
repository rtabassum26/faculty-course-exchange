"""Forms for AI-led intake and exceptional human clarification."""

from django import forms
from exchange.models import CourseSection


class RequestSubmissionForm(forms.Form):
    original_text = forms.CharField(
        label="What would you like to exchange?", strip=False,
        widget=forms.Textarea(attrs={"rows": 5, "placeholder":
            "I currently teach CSE101 and would like CSE102 because I have taught it before."}),
        help_text="Include the current course, desired course, and reason. AI will find matching faculty.",
    )

    def clean_original_text(self):
        text = self.cleaned_data["original_text"]
        if not text.strip():
            raise forms.ValidationError("Please describe your exchange request.")
        return text


class ExtractionCorrectionForm(forms.Form):
    current_course = forms.CharField(label="Current course code or title", max_length=200)
    desired_course = forms.CharField(label="Desired course code or title", max_length=200)
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}))
    requester_section = forms.ModelChoiceField(
        queryset=CourseSection.objects.none(), required=False,
        label="Your section (only needed if you teach more than one section of this course)",
    )

    def __init__(self, *args, requester, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["requester_section"].queryset = requester.teaching_sections.select_related("course")


class SendRequestForm(forms.Form):
    partner_section_id = forms.IntegerField(min_value=1)
