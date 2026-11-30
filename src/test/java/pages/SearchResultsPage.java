package pages;

import com.codeborne.selenide.ElementsCollection;
import com.codeborne.selenide.SelenideElement;
import io.qameta.allure.Step;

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

    @Step("Проверить наличие текста «{expectedText}» в результатах поиска")
    public SearchResultsPage shouldHaveResult(String expectedText) {
        resultsList.shouldHave(text(expectedText));
        return this;
    }

    @Step("Открыть репозиторий «{repositoryPath}»")
    public RepositoryPage openRepository(String repositoryPath) {
        $("[data-testid='results-list'] a[href='/" + repositoryPath + "']")
                .shouldBe(visible)
                .click();
        return new RepositoryPage();
    }

    @Step("Проверить, что выдача поиска пуста")
    public SearchResultsPage shouldBeEmpty() {
        emptyResultsHeading.shouldBe(visible);
        resultCards.shouldHave(size(0));
        return this;
    }
}
