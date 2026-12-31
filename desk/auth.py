from django.contrib.auth.backends import ModelBackend


class OwnerBackend(ModelBackend):
    """There is no workspace sharing in this deployment."""

    def user_can_authenticate(self, user):
        return user.username == "owner" and super().user_can_authenticate(user)
