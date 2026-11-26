"""The `AppConfig` (Plan WT15-SDK-00014 D20): `ready()` names the framework `django/<version>` and builds nothing."""

from __future__ import annotations

from django.apps import AppConfig

from watchtower15._core import user_agent


class WatchTower15Config(AppConfig):
    """`INSTALLED_APPS += ["watchtower15.integrations.django"]`."""

    name = "watchtower15.integrations.django"
    label = "watchtower15"
    verbose_name = "WatchTower15"

    def ready(self) -> None:
        import django

        user_agent.set_framework("django", django.get_version())
