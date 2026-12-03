"""Forms for coordinator decisions."""

from django import forms

from exchange.models import Decision


class DecisionForm(forms.Form):
    action = forms.ChoiceField(
        choices=Decision.Action.choices,
        label="Decision",
    )

    reason = forms.CharField(
        required=False,
        label="Reason",
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Required when rejecting an exchange.",
    )

    def clean(self):
        cleaned_data = super().clean()

        if (
            cleaned_data.get("action") == Decision.Action.REJECT
            and not cleaned_data.get("reason", "").strip()
        ):
            self.add_error("reason", "A rejection reason is required.")

        return cleaned_data