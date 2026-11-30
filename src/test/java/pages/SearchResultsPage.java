package pages;

import com.codeborne.selenide.ElementsCollection;
import com.codeborne.selenide.SelenideElement;

import static com.codeborne.selenide.CollectionCondition.size;
import static com.codeborne.selenide.Condition.exactText;
import static com.codeborne.selenide.Condition.text;
import static com.codeborne.selenide.Condition.visible;
import static com.codeborne.selenide.Selenide.$;
import static com.codeborne.selenide.Selenide.$$;

public class SearchResultsPage {
    private final SelenideElement resultsList = $("[data-testid='results-list']");
    private final SelenideElement emptyResultsHeading =
            $$("main h3").findBy(exactText("Your search did not match any repositories"));
    private final ElementsCollection resultCards = $$("[data-testid='results-list'] > *");

    public SearchResultsPage shouldHaveResult(String expectedText) {
        resultsList.shouldHave(text(expectedText));
        return this;
    }

    public RepositoryPage openRepository(String repositoryPath) {
        $("[data-testid='results-list'] a[href='/" + repositoryPath + "']")
                .shouldBe(visible)
                .click();
        return new RepositoryPage();
    }

    public SearchResultsPage shouldBeEmpty() {
        emptyResultsHeading.shouldBe(visible);
        resultCards.shouldHave(size(0));
        return this;
    }
}
