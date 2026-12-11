"""Render with the Cori Piper voice at length scale 1.18 for this clip’s pacing."""

from manim import *

INK = "#E8EAF0"
SURFACE = "#182233"
BLUE = "#79C9FF"
GOLD = "#FFC177"
MINT = "#75E6B7"


class WhenThePreviewOpens(Scene):
    def card(self, label, center, color, width=3.1):
        frame = RoundedRectangle(width=width, height=0.95, corner_radius=0.18,
                                 stroke_color=color, fill_color=SURFACE, fill_opacity=1)
        text = Text(label, font_size=26, color=INK).move_to(frame)
        return VGroup(frame, text).move_to(center)

    def construct(self):
        self.camera.background_color = "#101827"
        plan = self.card("Plan review", LEFT * 3.65 + UP * 1.1, BLUE)
        revision = self.card("Revise plan", LEFT * 3.65 + DOWN * 1.1, GOLD)
        return_arrow = CurvedArrow(plan.get_bottom(), revision.get_top(), angle=-0.7,
                                   color=GOLD)
        self.add(plan)
        self.play(FadeIn(revision), Create(return_arrow), run_time=1)
        self.wait(3)

        preview = self.card("Written preview", UP * 1.1, MINT)
        publish = Arrow(plan.get_right(), preview.get_left(), buff=0.06, color=MINT, tip_length=0.16)
        self.play(FadeOut(revision), FadeOut(return_arrow), FadeIn(preview), Create(publish),
                  run_time=1)
        self.wait(3)

        browser = self.card("Study room", RIGHT * 3.65 + UP * 1.1, MINT)
        open_page = Arrow(preview.get_right(), browser.get_left(), buff=0.06, color=MINT, tip_length=0.16)
        diagram = self.card("Design diagram", RIGHT * 3.65 + DOWN * 0.2, BLUE)
        clip = self.card("Manim rendering", RIGHT * 3.65 + DOWN * 1.5, GOLD)
        self.play(FadeIn(browser), Create(open_page), FadeIn(diagram), FadeIn(clip),
                  run_time=1.2)
        self.wait(3.8)

        progress = Line(LEFT, RIGHT, color=GOLD, stroke_width=6)
        progress.next_to(clip, DOWN, buff=0.35)
        self.play(Create(progress), run_time=3.2)
        self.wait(1.8)
