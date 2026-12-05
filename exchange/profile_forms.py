"""Form for updating the signed-in user's professional profile."""

from django import forms

from exchange.models import UserProfile


class UserProfileForm(forms.ModelForm):
    first_name = forms.CharField(
        max_length=150,
        required=False,
        label="First name",
    )

    last_name = forms.CharField(
        max_length=150,
        required=False,
        label="Last name",
    )

    class Meta:
        model = UserProfile

        fields = [
            "first_name",
            "last_name",
            "department",
            "position",
            "joining_date",
            "bio",
            "research_interests",
        ]

        labels = {
            "position": "Position",
            "joining_date": "Institutional joining date",
            "bio": "About you",
            "research_interests": "Research interests",
        }

        widgets = {
            "joining_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={"type": "date"},
            ),
            "bio": forms.Textarea(
                attrs={
                    "rows": 4,
                    "placeholder": "A short introduction about yourself.",
                },
            ),
            "research_interests": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Your research areas and interests.",
                },
            ),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["first_name"].initial = user.first_name
        self.fields["last_name"].initial = user.last_name