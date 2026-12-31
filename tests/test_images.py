"""Images: naming from captions, the furniture census, and the heading handoff."""

import json
import os
import tempfile
import unittest

from lxml import etree

from epub2docx.html_walker import (
    walk_body, ImagePolicy, AddImage, AddHeading, StartParagraph, AddRun,
)
from epub2docx.image_extractor import (
    camel_case, split_credit, survey_images, ImageLibrary, lookup_image,
    write_manifest, HEADING_PLACEHOLDER,
)
from epub2docx.md_writer import _render_image
from epub2docx.heading_stamp import stamp_headings


def _body(html):
    return etree.fromstring("<body>%s</body>" % html)


def _library(names, folder="Book images", decorative=()):
    images = {"images/" + n: b"\xff\xd8\xff" + n.encode() for n in names}
    return ImageLibrary(images, folder, set(decorative))


def _policy(library, decorative=()):
    return ImagePolicy(
        enabled=True,
        decorative=set(decorative),
        register=lambda src, caption, label: library.register(
            src, caption=caption, label=label),
    )


class _Item:
    """Stands in for a parsed spine item; the census only reads the bytes."""

    def __init__(self, html):
        self.content_bytes = html.encode()


class TestNaming(unittest.TestCase):
    def test_credit_splits_off_the_artist(self):
        self.assertEqual(
            split_credit("A Nebula-class Star Destroyer (John Artman)"),
            ("A Nebula-class Star Destroyer", "John Artman"))

    def test_caption_without_a_credit_keeps_the_whole_phrase(self):
        self.assertEqual(split_credit("XIM'S XOLOCHI DREADNOUGHT"),
                         ("XIM'S XOLOCHI DREADNOUGHT", ""))

    def test_a_parenthetical_aside_is_not_an_artist(self):
        subject, artist = split_credit("The fleet at Endor (see above)")
        self.assertEqual(artist, "")
        self.assertEqual(subject, "The fleet at Endor (see above)")

    def test_camel_case_keeps_acronyms_among_cased_words(self):
        self.assertEqual(camel_case("A Nebula-class Star Destroyer"),
                         "ANebulaClassStarDestroyer")
        self.assertEqual(camel_case("A TIE Fighter over Endor"),
                         "ATIEFighterOverEndor")

    def test_camel_case_does_not_shout_a_shouted_label(self):
        self.assertEqual(camel_case("AAT ARMORED ASSAULT TANK"),
                         "AATArmoredAssaultTank")
        self.assertEqual(camel_case("ARC-170 FIGHTER"), "ARC170Fighter")

    def test_apostrophes_join_rather_than_split(self):
        self.assertEqual(camel_case("Xim's Eibon Scimitar"), "XimsEibonScimitar")

    def test_names_collide_into_numbered_variants(self):
        lib = _library(["a.jpg", "b.jpg"])
        first = lib.register("images/a.jpg", caption="The Fleet (Ansel Hsiao)")
        second = lib.register("images/b.jpg", caption="The Fleet (Ansel Hsiao)")
        self.assertEqual(os.path.basename(first), "TheFleet_AnselHsiao.jpg")
        self.assertEqual(os.path.basename(second), "TheFleet_AnselHsiao_2.jpg")

    def test_uncaptioned_images_are_named_for_their_section(self):
        lib = _library(["a.jpg", "b.jpg"])
        first = lib.register("images/a.jpg", label="The Republic Navy")
        second = lib.register("images/b.jpg", label="The Republic Navy")
        self.assertTrue(first.endswith("TheRepublicNavy_01.jpg"))
        self.assertTrue(second.endswith("TheRepublicNavy_02.jpg"))

    def test_registering_the_same_image_twice_reuses_one_name(self):
        lib = _library(["a.jpg"])
        self.assertEqual(lib.register("images/a.jpg", caption="Ships"),
                         lib.register("images/a.jpg", caption="Something else"))

    def test_an_image_with_no_bytes_is_not_registered(self):
        self.assertIsNone(_library(["a.jpg"]).register("images/missing.jpg"))


class TestCensus(unittest.TestCase):
    def test_a_small_image_used_often_is_furniture(self):
        items = [_Item('<p><img src="images/bullet.jpg"/>one</p>'
                       '<p><img src="images/bullet.jpg"/>two</p>'
                       '<p><img src="images/bullet.jpg"/>three</p>'
                       '<p><img src="images/plate.jpg"/></p>')]
        images = {"images/bullet.jpg": b"x" * 5_000,
                  "images/plate.jpg": b"x" * 300_000}
        uses, decorative = survey_images(items, images)
        self.assertEqual(uses["bullet.jpg"], 3)
        self.assertEqual(decorative, {"bullet.jpg"})

    def test_a_big_image_used_often_is_still_an_illustration(self):
        items = [_Item('<p><img src="images/plate.jpg"/></p>' * 4)]
        _, decorative = survey_images(items, {"images/plate.jpg": b"x" * 300_000})
        self.assertEqual(decorative, set())

    def test_lookup_tolerates_path_mismatches(self):
        images = {"OEBPS/images/a.jpg": b"bytes"}
        self.assertEqual(lookup_image("images/a.jpg", images), b"bytes")
        self.assertEqual(lookup_image("../images/a.jpg", images), b"bytes")


class TestWalk(unittest.TestCase):
    def test_an_image_keeps_the_caption_that_follows_it(self):
        lib = _library(["plate.jpg"])
        ops, _, _ = walk_body(_body(
            '<p class="center"><img src="images/plate.jpg"/></p>'
            '<p class="caption">Rakatan warriors storm a Killik nest '
            '(Darren Tan)</p>'
        ), images=_policy(lib))
        images = [op for op in ops if isinstance(op, AddImage)]
        self.assertEqual(len(images), 1)
        self.assertTrue(images[0].caption.endswith("(Darren Tan)"))
        self.assertTrue(images[0].relpath.endswith(
            "RakatanWarriorsStormAKillikNest_DarrenTan.jpg"))

    def test_the_caption_block_is_not_repeated_as_a_paragraph(self):
        lib = _library(["plate.jpg"])
        ops, _, _ = walk_body(_body(
            '<p class="center"><img src="images/plate.jpg"/></p>'
            '<p class="caption">A ship (Someone)</p>'
        ), images=_policy(lib))
        self.assertFalse([op for op in ops if isinstance(op, AddRun)])

    def test_a_caption_in_a_div_counts_too(self):
        lib = _library(["plate.jpg"])
        ops, _, _ = walk_body(_body(
            '<p class="center"><img src="images/plate.jpg"/></p>'
            '<div class="caption">B1 BATTLE DROID</div>'
        ), images=_policy(lib))
        self.assertEqual([op.caption for op in ops if isinstance(op, AddImage)],
                         ["B1 BATTLE DROID"])

    def test_images_are_dropped_without_a_policy(self):
        ops, _, _ = walk_body(
            _body('<p class="center"><img src="images/plate.jpg"/></p>'))
        self.assertFalse([op for op in ops if isinstance(op, AddImage)])

    def test_a_glyph_bullet_turns_its_line_into_a_list_item(self):
        lib = _library(["bullet.jpg"])
        ops, _, _ = walk_body(_body(
            '<p class="hanging1"><img src="images/bullet.jpg"/> '
            '<strong>Squad</strong> (8 troopers)</p>'
        ), images=_policy(lib, decorative=["bullet.jpg"]))
        starts = [op for op in ops if isinstance(op, StartParagraph)]
        self.assertTrue(starts)
        self.assertEqual(starts[0].style, "list_item")
        self.assertFalse([op for op in ops if isinstance(op, AddImage)])

    def test_a_heading_that_is_only_a_picture_keeps_its_src(self):
        lib = _library(["banner.jpg"])
        ops, _, _ = walk_body(
            _body('<h2 class="section"><img src="images/banner.jpg" alt=""/></h2>'),
            images=_policy(lib))
        headings = [op for op in ops if isinstance(op, AddHeading)]
        self.assertEqual(len(headings), 1)
        self.assertEqual(headings[0].text, "")
        self.assertEqual(headings[0].image_src, "images/banner.jpg")
        self.assertEqual(headings[0].level, 2)

    def test_a_picture_heading_vanishes_without_a_policy(self):
        ops, _, _ = walk_body(
            _body('<h2 class="section"><img src="images/banner.jpg"/></h2>'))
        self.assertFalse([op for op in ops if isinstance(op, AddHeading)])

    def test_kindle_padding_is_not_content(self):
        ops, _, _ = walk_body(_body(
            '<div class="kf8TextboxPadding">This should not be visible</div>'
            '<p>Real text.</p>'))
        text = "".join(op.text for op in ops if isinstance(op, AddRun))
        self.assertEqual(text, "Real text.")

    def test_a_textbox_class_reads_as_a_set_off_box(self):
        ops, _, _ = walk_body(_body('<p class="textboxGreen">Sidebar body.</p>'))
        starts = [op for op in ops if isinstance(op, StartParagraph)]
        self.assertTrue(starts)
        self.assertEqual(starts[0].style, "block_quote")


class TestMarkdown(unittest.TestCase):
    def test_markdown_links_the_image_and_repeats_the_caption(self):
        blocks = _render_image(AddImage(
            src="images/a.jpg", relpath="Book images/A Ship.jpg",
            caption="A ship (Someone)"))
        self.assertEqual(blocks, [
            "![A ship (Someone)](Book%20images/A%20Ship.jpg)",
            "*A ship (Someone)*",
        ])

    def test_an_unregistered_image_renders_nothing(self):
        self.assertEqual(_render_image(AddImage(src="x", relpath="")), [])


class TestHeadingHandoff(unittest.TestCase):
    def test_stamping_fills_placeholders_and_updates_the_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            placeholder = HEADING_PLACEHOLDER.format(name="HeadingImage001.jpg")
            with open(os.path.join(tmp, "01 - Chapter One.md"), "w",
                      encoding="utf-8") as f:
                f.write("# Chapter One\n\n## %s\n\nBody.\n" % placeholder)
            lib = _library(["banner.jpg"])
            lib.register("images/banner.jpg", role="heading",
                         name_hint="HeadingImage001")
            write_manifest(tmp, "Book", lib, [
                {"image": "HeadingImage001.jpg", "placeholder": placeholder,
                 "in": "01 - Chapter One.md"}])

            stamped, missing = stamp_headings(
                tmp, {"HeadingImage001.jpg": "THE HUTTS AT WAR"})

            self.assertEqual(stamped, 1)
            self.assertEqual(missing, [])
            with open(os.path.join(tmp, "01 - Chapter One.md"),
                      encoding="utf-8") as f:
                text = f.read()
            self.assertIn("## THE HUTTS AT WAR", text)
            self.assertNotIn("HEADING IMAGE", text)
            with open(os.path.join(tmp, "IMAGE MANIFEST.json"),
                      encoding="utf-8") as f:
                manifest = json.load(f)
            self.assertEqual(manifest["unresolved_headings"], [])
            self.assertEqual(manifest["resolved_headings"][0]["resolved_to"],
                             "THE HUTTS AT WAR")

    def test_stamping_reports_the_headings_it_still_cannot_fill(self):
        with tempfile.TemporaryDirectory() as tmp:
            placeholder = HEADING_PLACEHOLDER.format(name="HeadingImage007.jpg")
            with open(os.path.join(tmp, "01 - Chapter One.md"), "w",
                      encoding="utf-8") as f:
                f.write("## %s\n" % placeholder)
            stamped, missing = stamp_headings(tmp, {"other.jpg": "Something"})
            self.assertEqual(stamped, 0)
            self.assertEqual(missing, ["HeadingImage007.jpg"])


if __name__ == "__main__":
    unittest.main()
