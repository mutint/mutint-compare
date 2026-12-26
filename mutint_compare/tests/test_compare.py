"""The Compare page, now that it is a plugin.

These can only run in an assembled project. mutint-core has no plugin discovery of any kind,
so `./mutint test` cannot reach this file -- run it as `./mutint test mutint_compare`.
"""

import re

from django.contrib.auth.models import User
from django.test import TestCase

from mutint_experiment.models import (
    Experiment, Population, Project,
)
from mutint_sample.tests.second_caller import SecondCallerMixin
from mutint_sample.models import Mutation, MutationCall, Sample

PAGE = "/compare/"


class CompareTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create(username="owner", email="o@e.com", is_active=True)
        self.client.force_login(self.user)
        # Through the view: Project.objects.create leaves the owner without the guardian
        # grant, and get_experiment then refuses the page.
        created = self.client.post(
            "/project/create/", {"name": "P", "experiment": "E"}).json()
        self.experiment = Experiment.objects.get(pk=created["experiment_id"])

        from mutint_import.gd_import import prepare_experiment_by_id
        context = prepare_experiment_by_id(self.experiment.id)
        ale = Population.objects.create(experiment=self.experiment, name=1)
        self.sample = Sample.objects.create(
            population=ale, time_point=30000, name="1-1", is_clonal=True,
            source_name="1-30000-1-1")
        # `gene` must not be null: the builder hands it to mutint_common.util.get_gene_list,
        # which splits it unguarded. The column is nullable, so that is a trap rather than
        # a fixture detail -- but it is pre-existing and shared by every table page.
        self.mutation = Mutation.objects.create(
            mutation_type="SNP", start_position=1000, sequence_change="A>T",
            gene="thrA", experiment=self.experiment)
        MutationCall.objects.create(
            sample=self.sample, mutation=self.mutation,
            present=True, frequency=0.5)

    def _get(self, **params):
        params.setdefault("experiment_id", self.experiment.id)
        return self.client.get(PAGE, params)

    def test_the_page_renders_the_experiment(self):
        response = self._get()

        self.assertEqual(200, response.status_code)
        html = response.content.decode()
        self.assertIn("Compare", html)
        # The column is labeled by label, which prefers the isolate
        # description and falls back to the coordinate -- not by sample_name.
        self.assertIn("1 / 30000 / 1-1", html)

    def test_a_treatment_is_a_tab_and_narrows_nothing_on_the_server(self):
        """Treatments are a tab of their own, decided in the browser like Samples: drawn only
        when some sample carries one, with every sample's column sent and labelled. The
        query string narrows nothing any more -- there is no server-side picker for it to
        come from."""
        html = self._get().content.decode()
        self.assertNotIn('data-tab="treatments"', html)

        other = Population.objects.create(experiment=self.experiment, name=2)
        lactose = Sample.objects.create(
            population=other, time_point=30000, name="1-1", is_clonal=True,
            source_name="2-30000-1-1", treatment="lactose")
        self.sample.treatment = "glucose"
        self.sample.save(update_fields=["treatment"])
        MutationCall.objects.create(sample=lactose, mutation=self.mutation,
                                    present=True, frequency=1.0)

        html = self._get(treatment="lactose", population="2").content.decode()
        self.assertIn('data-tab="treatments"', html)
        self.assertIn('<li data-value="glucose" class="active">', html)
        self.assertIn('<li data-value="lactose" class="active">', html)
        self.assertIn('data-treatment="glucose"', html)
        self.assertIn('data-treatment="lactose"', html)
        self.assertIn('data-sample="%d"' % self.sample.id, html)
        self.assertIn('data-sample="%d"' % lactose.id, html)
        # The Samples menu names each sample's treatment beside it.
        self.assertIn('<span class="text-muted">glucose</span>', html)

    def test_the_tabs_are_in_order(self):
        """Treatments, Populations, Samples, Time Points, then the matrix's own, Sets last
        before Export. The reader's filter has no tab here for now; the Filter tab is the
        matrix's rules over the columns, not that."""
        import re

        self.sample.treatment = "glucose"
        self.sample.save(update_fields=["treatment"])
        ale = self.sample.population
        Sample.objects.create(population=ale, time_point=500, name="1-1", is_clonal=False,
                              source_name="1-500-1-1")
        html = self._get().content.decode()
        self.assertEqual(["treatments", "populations", "samples", "time", "types",
                          "references", "columns", "frequency", "match", "sets", "export"],
                         re.findall(r'data-toggle="tab" data-tab="(\w+)"', html))
        self.assertNotIn("pane-filter", html)
        # The thresholds sit on the Sets tab, beside the Show menu they decide.
        start = html.index('id="mutation_matrix-pane-sets"')
        sets = html[start:html.index('class="tab-pane', start)]
        self.assertIn('data-role="show"', sets)
        self.assertIn('data-set-param="convergent"', sets)

    def test_every_call_is_sent_and_the_filter_is_the_browsers_to_apply(self):
        """The reader's filter excludes nothing on the server: it travels in the page, and
        the call it would hide is still in the rows for the browser to drop -- and to bring
        back without a round trip when the filter is cleared."""
        response = self._get(min_freq="80")
        html = response.content.decode()
        self.assertIn('"min_freq": 80', html)
        self.assertIn('"id": %d' % self.mutation.id, html)

    def test_the_show_menu_offers_convergent_and_fixed(self):
        """The two sets are always offered, and counted by the browser, which decides what
        they hold over what is shown."""
        html = self._get().content.decode()
        self.assertIn('data-role="show"', html)
        self.assertIn('<li data-value="convergent" data-client-set>', html)
        self.assertIn('<li data-value="fixed" data-client-set>', html)
        self.assertIn("compare_sets.js", html)

    def test_the_thresholds_are_boxes_the_browser_reads(self):
        """No parameters and no session: the boxes carry `data-set-param`, the matrix
        remembers them as a preference and hands them to the sets."""
        html = self._get(convergent_min="3").content.decode()
        self.assertRegex(html, r'data-set-param="convergent"[^>]*value="2"')
        self.assertRegex(html, r'data-set-param="fixed"[^>]*value="1"')

    def test_the_curate_column_is_for_readers_who_can_edit(self):
        """The owner gets the Curate column first; a reader with read access does not."""
        from mutint_experiment.permissions import grant_project_access

        html = self._get().content.decode()
        self.assertIn('<th class="breseq-curate" data-key="curate"></th>', html)
        self.assertIn('"curate_edit_url"', html)

        reader = User.objects.create(username="reader", email="r@e.com", is_active=True)
        grant_project_access(self.experiment.project, reader, "read", granted_by=self.user)
        self.client.force_login(reader)
        html = self._get().content.decode()
        self.assertIn("1 / 30000 / 1-1", html)
        self.assertNotIn('data-key="curate"', html)
        self.assertNotIn("curate_edit_url", html)

    def test_it_is_reachable_by_name(self):
        """The nav entry and breseq_table's link both reverse 'compare' rather than
        hardcoding a path, so the name is part of the contract."""
        from django.urls import reverse

        self.assertEqual(PAGE, reverse("compare"))

    def test_it_registers_a_nav_entry(self):
        from mutint_common.nav_registry import EXPERIMENT_SECTION, get_nav_items

        labels = [item["label"] for item in get_nav_items(EXPERIMENT_SECTION)]
        self.assertIn("Compare", labels)

    def test_the_per_sample_page_links_here(self):
        """Core renders that link only when this route resolves, so with the plugin
        installed it must be present."""
        html = self.client.get(
            "/mutations/breseq", {"experiment_id": self.experiment.id}
        ).content.decode()

        self.assertIn(PAGE, html)
        self.assertIn("all samples", html)

    def test_it_renders_the_readers_own_filter_controls(self):
        """Two tests stood here: one that this page owned a `Show Experiment Filtered`
        checkbox, and one that Fixation and Converge did *not* render it -- it was gated on a
        flag only this view set, because it had rendered inert on the pages that never read it
        back.

        Both are gone with the checkbox. It offered to see through the *shared* filter, which
        is not a question a reader has about their own, and the controls gate themselves on
        having an experiment rather than on a flag each page must remember. So the assertion
        inverts: every page sharing this template gets working controls."""
        html = self._get().content.decode()

        # The frequency range, on the Frequency tab. The ignored-genes box is not offered for
        # now, and the page applies no gene list without it.
        self.assertIn('data-role="filter-min"', html)
        self.assertNotIn('data-role="filter-genes"', html)
        self.assertNotIn('name="show_exp_filtered"', html)
        self.assertNotIn('name="show_global_filtered"', html)

    def test_the_retired_pages_are_gone(self):
        """Fixed Mutations and Converged Mutations were pages of their own and are the Show
        menu now; this used to fetch /fixation to check it rendered the filter too."""
        for path in ("/fixation/", "/converge/"):
            with self.subTest(path=path):
                response = self.client.get(path, {"experiment_id": self.experiment.id})
                self.assertEqual(404, response.status_code)

    def test_the_table_is_the_mutation_matrix(self):
        """Core's matrix, with this experiment's samples as columns and the two menus.

        Nothing of the old table survives here: no tag endpoints, no tag menus, no colvis
        button. Tagging left Compare when the matrix arrived -- the page reads, the editor
        writes.
        """
        html = self._get().content.decode()

        self.assertIn("data-mutation-matrix", html)
        self.assertIn('<th class="breseq-sample sample-palette-0 treatment-palette-none"', html)
        self.assertIn("1 / 30000 / 1-1", html)
        self.assertIn('data-role="columns"', html)
        self.assertIn('data-role="samples"', html)
        self.assertIn("mutation_matrix.js", html)
        self.assertNotIn("toggle-mut-tag", html)
        self.assertNotIn("toggle-rep-tag", html)
        self.assertNotIn("fa-tags", html)
        self.assertNotIn("add_to_exp_filter", html)

    def test_no_experiment_selected_is_explained(self):
        response = self.client.get(PAGE)

        self.assertEqual(200, response.status_code)
        self.assertIn("Select an experiment", response.content.decode())

    def test_a_project_you_cannot_view_is_refused(self):
        stranger = User.objects.create(username="stranger", email="s@e.com", is_active=True)
        self.client.force_login(stranger)

        html = self._get().content.decode()

        self.assertNotIn("1 / 30000 / 1-1", html)

    # --- a mutation nobody called ---------------------------------------------------------
    #
    # Core covers `build_matrix` directly, but this is the table people actually
    # read an experiment from, and it is the reason the gap mattered: a mutation added
    # through /curate/add was stored, listed on the editor's own per-sample page,
    # and absent here -- which reads as the add having silently failed.

    def _add_by_hand(self, position=7777):
        
        from mutint_curate.record_builder import build_call

        mutation = Mutation.objects.create(
            mutation_type="SNP", start_position=position, sequence_change="C>G",
            gene="ilvG", experiment=self.experiment)
        MutationCall.objects.create(
            sample=self.sample, mutation=mutation,
            **build_call(1.0))
        return mutation

    def test_a_hand_added_mutation_has_a_row_on_the_compare_page(self):
        self._add_by_hand()

        html = self._get().content.decode("utf-8")

        self.assertIn("7,777", html)
        self.assertIn("ilvG", html)

    def test_the_called_mutation_is_still_there_beside_it(self):
        """The fix widened what renders; it must not have swapped one rule for another that
        drops what the old one caught."""
        self._add_by_hand()

        html = self._get().content.decode("utf-8")

        self.assertIn("1,000", html)
        self.assertIn("thrA", html)


class SecondCallerTestCase(SecondCallerMixin, TestCase):
    setUp = CompareTestCase.setUp

    def answers(self):
        """What the page shows before a reader hides anybody. The rest of what it is sent is who
        said so, which another caller does change."""
        response = self.client.get(PAGE, {"experiment_id": self.experiment.id})
        self.assertIn("thrA", response.content.decode())
        matrix = response.context["matrix"]
        shown = []
        for row in matrix.rows:
            cells = []
            for cell in row["samples"]:
                if cell and "c" in cell:
                    # What the browser takes from what every caller said is what the server
                    # counted.
                    said = next(word for word in cell["c"] if word[4] in ("", "k"))
                    self.assertEqual(cell["f"], said[1] or "\u2713")
                cells.append(cell and [cell["f"], cell["s"], cell["p"]])
            shown.append([row["id"], row["gene"], cells])
        return [shown, [sample.label for sample in matrix.samples]]
