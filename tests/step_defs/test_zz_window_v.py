"""Step definitions for features/zz_window_v.feature."""
from pytest_bdd import given, then, scenarios

from config.paths import feature_path

scenarios(str(feature_path("zz_window_v")))


@given("I open the home page for the promotional video")
def open_home_for_video(home_page, base_url):
    home_page.open_home_page(base_url)


@then("the promotional video player is showing")
def assert_video_player(home_page):
    home_page.wait_for_promo_video_player()
