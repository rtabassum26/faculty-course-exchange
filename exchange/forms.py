"""Forms for faculty exchange requests."""

from django import forms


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