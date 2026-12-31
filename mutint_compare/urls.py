from django.urls import re_path
from mutint_common.guard_registry import costly

import mutint_compare.views


urlpatterns = [
    re_path(r'^$', costly(mutint_compare.views.mutation_table), name='compare'),
]
