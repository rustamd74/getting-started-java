import org.junit.jupiter.api.Test;

import static com.codeborne.selenide.CollectionCondition.size;
import static com.codeborne.selenide.Condition.exactText;
import static com.codeborne.selenide.Condition.text;
import static com.codeborne.selenide.Condition.visible;
import static com.codeborne.selenide.Selenide.$;
import static com.codeborne.selenide.Selenide.$$;
import static com.codeborne.selenide.Selenide.open;
import static com.codeborne.selenide.Selenide.webdriver;
import static com.codeborne.selenide.WebDriverConditions.url;

public class SearchTests extends TestBase {
    @Test
    void successfulSearchTest() {
        open("/search");
        $("[aria-label='Search GitHub']").setValue("qa.guru").pressEnter();
        $("[data-testid='results-list']").shouldHave(text("QA.GURU"));
    }

    @Test
    void repositorySearchTest() {
        open("/search");
        $("[aria-label='Search GitHub']").setValue("qa-guru/getting-started-java").pressEnter();
        $("[data-testid='results-list'] a[href='/qa-guru/getting-started-java']")
                .shouldBe(visible)
                .click();
        webdriver().shouldHave(url("https://github.com/qa-guru/getting-started-java"));
        $("[data-testid='repo-name-link']").shouldBe(visible).shouldHave(exactText("getting-started-java"));
    }

    @Test
    void emptySearchResultsTest() {
        open("/search");
        $("[aria-label='Search GitHub']").setValue("stars:<0").pressEnter();
        $$("main h3").findBy(exactText("Your search did not match any repositories")).shouldBe(visible);
        $$("[data-testid='results-list'] > *").shouldHave(size(0));
    }
}
