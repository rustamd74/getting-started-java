package tests;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import pages.SearchPage;

public class SearchTests extends TestBase {
    private final SearchPage searchPage = new SearchPage();

    @Test
    @DisplayName("Успешный поиск на GitHub")
    void successfulSearchTest() {
        searchPage
                .open()
                .searchFor("qa.guru")
                .shouldHaveResult("CI_CONTROLLED_ASSERTION_FAILURE");
    }

    @Test
    @DisplayName("Поиск и открытие конкретного репозитория")
    void repositorySearchTest() {
        searchPage
                .open()
                .searchFor("qa-guru/getting-started-java")
                .openRepository("qa-guru/getting-started-java")
                .shouldHaveUrl("https://github.com/qa-guru/getting-started-java")
                .shouldHaveName("getting-started-java");
    }

    @Test
    @DisplayName("Проверка пустой выдачи поиска")
    void emptySearchResultsTest() {
        searchPage
                .open()
                .searchFor("stars:<0")
                .shouldBeEmpty();
    }
}
