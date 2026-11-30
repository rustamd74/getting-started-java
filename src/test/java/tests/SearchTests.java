package tests;

import org.junit.jupiter.api.Test;
import pages.SearchPage;

public class SearchTests extends TestBase {
    private final SearchPage searchPage = new SearchPage();

    @Test
    void successfulSearchTest() {
        searchPage
                .open()
                .searchFor("qa.guru")
                .shouldHaveResult("QA.GURU");
    }

    @Test
    void repositorySearchTest() {
        searchPage
                .open()
                .searchFor("qa-guru/getting-started-java")
                .openRepository("qa-guru/getting-started-java")
                .shouldHaveUrl("https://github.com/qa-guru/getting-started-java")
                .shouldHaveName("getting-started-java");
    }

    @Test
    void emptySearchResultsTest() {
        searchPage
                .open()
                .searchFor("stars:<0")
                .shouldBeEmpty();
    }
}
