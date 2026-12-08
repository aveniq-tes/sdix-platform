from django import forms


class MiniAdminLoginForm(forms.Form):
    identifier = forms.CharField(
        label="Username or email",
        max_length=254,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "username",
                "autofocus": True,
                "autocapitalize": "none",
                "spellcheck": "false",
            }
        ),
    )
    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class MiniAdminUserSearchForm(forms.Form):
    q = forms.CharField(required=False, max_length=150, label="Search users")
    status = forms.ChoiceField(
        required=False,
        choices=(
            ("", "All statuses"),
            ("active", "Active"),
            ("inactive", "Inactive"),
        ),
        label="Status",
    )
