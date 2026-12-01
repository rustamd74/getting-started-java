pipeline {
    agent { label 'java-jdk21' }

    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        disableRestartFromStage()
    }

    parameters {
        string(name: 'BROWSER_SIZE', defaultValue: '1920x1080', description: 'Размер окна Chromium (ШxВ)')
        booleanParam(name: 'ALLOW_CHROMIUM_NO_SANDBOX', defaultValue: false,
                     description: 'Только после разрешения владельца школьного агента')
        booleanParam(name: 'SEND_TELEGRAM', defaultValue: false,
                     description: 'Отправить уведомление через Jenkins Credentials')
    }

    stages {
        stage('Checkout') {
            options { timeout(time: 5, unit: 'MINUTES') }
            steps {
                deleteDir()
                script {
                    env.CLEAN_WORKSPACE = 'true'
                    def revision = checkout scm
                    env.CI_SHA = revision.GIT_COMMIT
                    env.CI_BRANCH = revision.GIT_BRANCH
                }
            }
        }

        stage('Compile') {
            options { timeout(time: 15, unit: 'MINUTES') }
            steps {
                script {
                    int exitCode = sh(returnStatus: true, script: '''#!/bin/bash
set -o pipefail
mkdir -p build/ci || exit 1
./gradlew compileTestJava 2>&1 | tee build/ci/compile.log
''')
                    env.COMPILE_OUTCOME = exitCode == 0 ? 'success' : 'failure'
                    if (exitCode != 0) {
                        error("Компиляция завершилась с кодом ${exitCode}.")
                    }
                }
            }
        }

        stage('UI tests') {
            options { timeout(time: 25, unit: 'MINUTES') }
            steps {
                script {
                    if (!(params.BROWSER_SIZE ==~ /[1-9][0-9]{2,3}x[1-9][0-9]{2,3}/)) {
                        error('Введите размер окна в формате 1920x1080.')
                    }
                    if (!params.ALLOW_CHROMIUM_NO_SANDBOX) {
                        error('Запуск Chromium на этом агенте требует согласованного разрешения ALLOW_CHROMIUM_NO_SANDBOX.')
                    }
                    env.UI_TESTS_STARTED = 'true'
                    echo 'Chromium запускается без встроенной песочницы по явному разрешению.'
                    int exitCode = sh(returnStatus: true, script: '''#!/bin/bash
./gradlew test --rerun --console=plain -DbaseUrl=https://github.com -Dbrowser=chrome \
    "-DbrowserSize=$BROWSER_SIZE" -Dheadless=true -Dselenide.browserBinary=/usr/bin/chromium \
    -Dwebdriver.chrome.driver=/usr/bin/chromedriver -Djenkins.chromium.noSandbox=true \
    2>&1 | tee build/ci/ui-tests-gradle.log
codes=("${PIPESTATUS[@]}")
if (( codes[1] != 0 )); then
    exit 125
fi
exit "${codes[0]}"
''')
                    env.TESTS_OUTCOME = exitCode == 0 ? 'success' : 'failure'
                    env.GRADLE_TEST_EXIT = exitCode.toString()
                    echo "Код завершения команды тестов: ${exitCode}"
                }
            }
        }

    }

    post {
        always {
            script {
                boolean resultsProcessed = false
                if (env.UI_TESTS_STARTED == 'true') {
                    boolean interrupted = currentBuild.currentResult == 'ABORTED' || !env.GRADLE_TEST_EXIT
                    catchError(buildResult: 'FAILURE', catchInterruptions: true) {
                        timeout(time: 2, unit: 'MINUTES') {
                            processResults(interrupted)
                        }
                        resultsProcessed = true
                    }
                }
                if (env.CLEAN_WORKSPACE == 'true') {
                    catchError(buildResult: 'FAILURE', catchInterruptions: true) {
                        archiveRawResults()
                    }
                }
                if (resultsProcessed && env.ARCHIVE_OUTCOME == 'success') {
                    catchError(buildResult: 'FAILURE', catchInterruptions: true) {
                        generateAndArchiveReport()
                    }
                }
            }
        }
        cleanup {
            script {
                if (!params.SEND_TELEGRAM) {
                    echo 'Предупреждение: Telegram отключён. Сборка может выполняться без Credentials.'
                } else if (env.CI_SHA) {
                    catchError(buildResult: 'SUCCESS', catchInterruptions: false,
                               message: 'Предупреждение: Telegram недоступен. Проверьте Jenkins Credentials и вывод уведомления.') {
                        withCredentials([
                            string(credentialsId: 'getting-started-java-telegram-bot-token', variable: 'TELEGRAM_BOT_TOKEN'),
                            string(credentialsId: 'getting-started-java-telegram-chat-id', variable: 'TELEGRAM_CHAT_ID')
                        ]) {
                            withEnv([
                                "CI_BUILD_RESULT=${currentBuild.currentResult}",
                                "UI_JOB_RESULT=${currentBuild.currentResult == 'ABORTED' ? 'cancelled' : currentBuild.currentResult.toLowerCase()}",
                                'CI_SYSTEM=Jenkins',
                                'DEPLOY_JOB_RESULT=skipped',
                                "TESTS_OUTCOME=${env.TESTS_OUTCOME ?: (env.UI_TESTS_STARTED == 'true' ? 'cancelled' : 'skipped')}",
                                "CI_RUN_URL=${env.BUILD_URL}"
                            ]) {
                                sh '''
set +x
python3 -S scripts/telegram_notify.py --junit-dir build/test-results/test
'''
                            }
                        }
                    }
                } else {
                    echo 'Предупреждение: Telegram пропущен, checkout не завершился.'
                }
            }
        }
    }
}

void processResults(boolean interrupted) {
    int gate = sh(returnStatus: true, script: interrupted
        ? 'python3 scripts/check_ui_results.py --jenkins-recover'
        : 'python3 scripts/check_ui_results.py --jenkins-exit "$GRADLE_TEST_EXIT"')
    if (interrupted && gate != 0) {
        env.RESULTS_OUTCOME = 'failure'
        error('Не удалось обработать доступные результаты прерванного запуска.')
    }
    if (!interrupted) {
        env.RESULTS_OUTCOME = gate in [0, 10] ? 'success' : 'failure'
        if (fileExists('build/ci/test-cause')) {
            env.JENKINS_TEST_CAUSE = readFile('build/ci/test-cause').trim()
        }
        if (gate == 10) {
            unstable('JUnit и Allure подтвердили падение тестовой проверки.')
        } else if (gate != 0) {
            currentBuild.result = 'FAILURE'
            echo 'Результаты тестов не прошли Quality Gate.'
        }
    }

    if (fileExists('build/ci/junit-files')) {
        env.JUNIT_OUTCOME = 'failure'
        catchError(buildResult: 'FAILURE', catchInterruptions: false) {
            junit testResults: readFile('build/ci/junit-files').trim(), skipMarkingBuildUnstable: true
            env.JUNIT_OUTCOME = 'success'
        }
    }
}

void generateAndArchiveReport() {
    def reportInput = fileExists('build/ci/results')
        ? readFile('build/ci/results').readLines().find { it.startsWith('report_input=') }
        : null
    if (!reportInput) {
        if (env.RESULTS_OUTCOME == 'success') {
            env.REPORT_OUTCOME = 'failure'
            error('Quality Gate завершён, но входные данные Allure Report отсутствуют.')
        }
        echo 'Allure Report пропущен: нет пригодных результатов.'
        return
    }

    env.REPORT_OUTCOME = 'failure'
    timeout(time: 5, unit: 'MINUTES') {
        withEnv(["ALLURE_REPORT_INPUT=${reportInput.substring('report_input='.length())}"]) {
            sh '''
set -e
npx --yes allure@3.21.0 generate --clean --output build/allure-report "$ALLURE_REPORT_INPUT"
test -s build/allure-report/index.html
'''
        }
    }
    env.REPORT_OUTCOME = 'success'

    env.ARCHIVE_OUTCOME = 'failure'
    archiveArtifacts artifacts: 'build/allure-report/**', allowEmptyArchive: false, onlyIfSuccessful: false
    env.ARCHIVE_OUTCOME = 'success'
}

void archiveRawResults() {
    env.ARCHIVE_OUTCOME = 'failure'
    def required = []
    if (env.COMPILE_OUTCOME) {
        required.add('build/ci/compile.log')
    }
    if (env.UI_TESTS_STARTED == 'true' && env.GRADLE_TEST_EXIT) {
        required.add('build/ci/ui-tests-gradle.log')
    }
    if (fileExists('build/ci/junit-files')) {
        required.addAll(readFile('build/ci/junit-files').trim().split(',').toList())
    } else if (env.RESULTS_OUTCOME == 'success') {
        required.add('build/ci/junit-files')
    }
    archiveArtifacts artifacts: 'build/ci/*.log,build/test-results/test/TEST-*.xml,build/allure-results/**,build/reports/tests/**',
                     allowEmptyArchive: required.isEmpty(),
                     onlyIfSuccessful: false

    def missing = []
    for (def path : required) {
        if (!fileExists(path)) {
            missing.add(path)
        }
    }
    if (env.RESULTS_OUTCOME == 'success' &&
        sh(returnStatus: true, script: 'set -- build/allure-results/*-result.json; test "$#" -eq 3 && test -f "$1" && test -f "$2" && test -f "$3"') != 0) {
        missing.add('build/allure-results/*-result.json (3 файла)')
    }
    if (missing) {
        error("Отсутствуют обязательные артефакты: ${missing.join(', ')}")
    }
    env.ARCHIVE_OUTCOME = 'success'
}
