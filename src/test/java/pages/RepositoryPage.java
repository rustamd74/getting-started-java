package pages;

import com.codeborne.selenide.SelenideElement;

import static com.codeborne.selenide.Condition.exactText;
import static com.codeborne.selenide.Condition.visible;
import static com.codeborne.selenide.Selenide.$;
import static com.codeborne.selenide.Selenide.webdriver;
import static com.codeborne.selenide.WebDriverConditions.url;

public class RepositoryPage {
    private final SelenideElement repositoryName = $("[data-testid='repo-name-link']");

    public RepositoryPage shouldHaveUrl(String expectedUrl) {
        webdriver().shouldHave(url(expectedUrl));
        return this;
    }

    public RepositoryPage shouldHaveName(String expectedName) {
        repositoryName.shouldBe(visible).shouldHave(exactText(expectedName));
        return this;
    }
}
