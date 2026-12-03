"""Forms for submitting and confirming faculty exchanges."""

from django import forms

from exchange.models import Course
from exchange.services.lookup import candidate_sections, own_sections


class RequestSubmissionForm(forms.Form):
    original_text = forms.CharField(
        label="Describe your exchange request",
        strip=False,
        widget=forms.Textarea(attrs={
            "rows": 5,
            "placeholder": (
                "I currently teach CSE101 and would like to exchange "
                "it for CSE102 because..."
            ),
        }),
        help_text=(
            "Include your current course, desired course, "
            "and reason. Your original text will be preserved."
        ),
    )

    def clean_original_text(self):
        text = self.cleaned_data["original_text"]

        if not text.strip():
            raise forms.ValidationError(
                "Please describe your exchange request."
            )

        return text


class PartnerLookupForm(forms.Form):
    requester_section = forms.ModelChoiceField(
        queryset=Course.objects.none(),
        label="Your section to exchange",
    )
    desired_course = forms.ModelChoiceField(
        queryset=Course.objects.none(),
        label="Course you want",
    )

    def __init__(self, *args, requester, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["requester_section"].queryset = own_sections(
            requester=requester,
        )
        self.fields["desired_course"].queryset = Course.objects.all()


class PartnerSectionField(forms.ModelChoiceField):
    def label_from_instance(self, section):
        return (
            f"{section.section_id} — "
            f"{section.assigned_faculty.username}"
        )


class ExchangeConfirmationForm(forms.Form):
    partner_section = PartnerSectionField(
        queryset=Course.objects.none(),
        label="Partner and section",
    )

    reason = forms.CharField(
        label="Confirmed reason",
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(
        self,
        *args,
        requester,
        offered_section,
        desired_course,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)

        self.fields["partner_section"].queryset = candidate_sections(
            requester=requester,
            requester_section_id=offered_section.pk,
            desired_course_id=desired_course.pk,
        )