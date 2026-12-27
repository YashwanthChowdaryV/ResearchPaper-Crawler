$ErrorActionPreference = "Stop"

$apiBase = "http://127.0.0.1:8000"
$keyword = "research"
$maxPages = 10
$maxPdfs = 25
$pollIntervalSeconds = 15
$skipExisting = $true
$forceReprocess = $false
$pauseBetweenJobsSeconds = 3
$maxJobMinutes = 90

$journals = @(
    "https://revistes.ub.edu/index.php/joned/issue/archive",
    "https://journals.ieditore.com/index.php/NEU/en/issue/archive",
    "https://phenomenajournal.com/index.php/phenomena/issue/archive",
    "https://www.revistaaen.es/index.php/aen/issue/archive",
    "https://psicologiaclinica.anpir.org/index.php/pc/issue/archive",
    "https://journalofpsychology.org/index.php/1/issue/archive",
    "https://www.nevrologiabg.com/journal/index.php/neurology/issue/archive",
    "https://ejournal.vfu.bg/index.php/vfu/en/catalog/category/psy/4",
    "https://revistas.pucp.edu.pe/index.php/psicologia/en/issue/view/2078",
    "https://anamentalhealth.com/index.php/pub/issue/archive",
    "https://revistas.iue.edu.co/index.php/Psicoespacios/issue/archive",
    "https://psychiatry-psychopharmacology.com/index.php/pub/issue/archive",
    "https://gaerpsy.com/index.php/ijspsy/issue/archive",
    "https://pt.ffri.hr/pt/issue/archive",
    "https://ehps.net/ehp/index.php/contents/issue/archive",
    "https://ijoper.com/index.php/ijoper/en/issue/archive",
    "https://journals.ku.edu/gjcpp/issue/archive",
    "https://pcsp.nationalregister.org/index.php/pcsp/issue/archive",
    "https://journals.uni-lj.si/psiholoska-obzorja/issue/archive",
    "https://revistafacso.ucentral.cl/index.php/liminales/issue/archive",
    "https://forum.iagp.com/revista/issue/archive",
    "https://www.abcogmus.com/journals/index.php/percepta/issue/archive",
    "https://revenferneurolenlinea.org.mx/index.php/enfermeria/issue/archive",
    "https://revistas.uchile.cl/index.php/RDP/issue/archive",
    "https://mnj.az/index.php/pub/issue/archive",
    "https://he01.tci-thaijo.org/index.php/jmht/issue/archive",
    "https://jptmh.com/index.php/jptmh/issue/archive",
    "https://ejmh.semmelweis.hu/index.php/ejmh/issue/archive",
    "https://www.reesme.com/archivo/",
    "https://actaneurologica.com/index.php/anc/issue/archive",
    "https://revistes.ub.edu/index.php/Anuario-psicologia/issue/archive",
    "https://ejop.psychopen.eu/index.php/ejop/issue/view/643",
    "https://ejournals.epublishing.ekt.gr/index.php/psychology/issue/view/29_1",
    "http://publicacoes.ispa.pt/index.php/ap/issue/archive",
    "https://apuntesdepsicologia.es/index.php/revista/issue/archive",
    "https://revistes.ub.edu/index.php/joned/issue/archive",
    "https://journals.ieditore.com/index.php/NEU/en/issue/archive",
    "https://phenomenajournal.com/index.php/phenomena/issue/archive",
    "https://revistas.uma.es/index.php/espsi/en/issue/archive",
    "https://www.revistaaen.es/index.php/aen/issue/archive",
    "https://repository.uaeh.edu.mx/revistas/index.php/atotonilco/issue/archive",
    "https://revistas.upch.edu.pe/index.php/RNP/issue/archive",
    "https://psicologiaclinica.anpir.org/index.php/pc/issue/archive",
    "https://journalofpsychology.org/index.php/1/issue/archive",
    "https://www.nevrologiabg.com/journal/index.php/neurology/issue/archive",
    "https://ejournal.vfu.bg/index.php/vfu/en/catalog/category/psy/4",
    "https://revistapsicologia.uchile.cl/index.php/RDP/issue/archive",
    "https://revistas.pucp.edu.pe/index.php/psicologia/en/issue/view/2078",
    "https://anamentalhealth.com/index.php/pub/issue/archive",
    "https://ojs-teste.biblioteca.unesp.br/index.php/brajosp/en/issue/archive",
    "https://revistas.iue.edu.co/index.php/Psicoespacios/issue/archive",
    "https://psychiatry-psychopharmacology.com/index.php/pub/issue/archive",
    "https://jperc.uobaghdad.edu.iq/index.php/jperc/issue/view/83",
    "https://gaerpsy.com/index.php/ijspsy/issue/archive",
    "https://actaneurologica.com/index.php/anc/issue/archive",
    "https://ehps.net/ehp/index.php/contents/issue/archive",
    "https://ijoper.com/index.php/ijoper/en/issue/archive",
    "https://www.psychodramajournal.com/index.php/asgppjournal/issue/archive",
    "https://ceskoslovenskapsychologie.cz/index.php/csps/issue/view/27",
    "https://journals.ajsrp.com/index.php/jeps/en/issue/archive",
    "https://pcsp.nationalregister.org/index.php/pcsp/issue/archive",
    "https://revistafacso.ucentral.cl/index.php/liminales/issue/archive",
    "https://www.bekhterevreview.com/jour/issue/archive",
    "https://www.abcogmus.com/journals/index.php/percepta/issue/archive",
    "https://revenferneurolenlinea.org.mx/index.php/enfermeria/issue/archive",
    "https://www.psychtech-journal.com/index.php/psychTech/issue/view/16",
    "https://mnj.az/index.php/pub/issue/archive",
    "https://he01.tci-thaijo.org/index.php/jmht/issue/archive",
    "https://svpin.org/index.php/en/menujournal-en",
    "https://jptmh.com/index.php/jptmh/issue/archive",
    "https://ejmh.semmelweis.hu/index.php/ejmh/issue/archive",
    "https://www.ccsenet.org/journal/index.php/jfr/issue/archives",
    "https://qascf.com/index.php/qas/issue/archive",
    "https://karyailham.com.my/index.php/fsat/issue/archive",
    "https://ffhdj.com/index.php/ffhd/issue/archive",
    "https://abs.serbiosoc.org.rs/index.php/abs/issue/archive",
    "https://nhs-journal.com/index.php/nhs",
    "https://www.itjfs.com/index.php/ijfs/it/issue/archive",
    "https://journal.utripoli.edu.ly/index.php/Alqalam/article/view/2022",
    "https://journal.paedcro.com/index.php/paedcro/issue/archive",
    "https://www.jhsci.ba/ojs/index.php/jhsci"
)

$resultsFolder = Join-Path (Get-Location) "results"
New-Item -ItemType Directory -Path $resultsFolder -Force | Out-Null

$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$csvPath = Join-Path $resultsFolder "research_batch_$timestamp.csv"

$results = [System.Collections.Generic.List[object]]::new()

Write-Host "`n==========================================" -ForegroundColor Cyan
Write-Host "       OJS 81-URL STRESS TEST RUNNER" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "Journals: $($journals.Count)"
Write-Host "Keyword: $keyword"
Write-Host "Max pages: $maxPages | Max PDFs per journal: $maxPdfs"
Write-Host "Skip existing: $skipExisting | Force reprocess: $forceReprocess"
Write-Host "Polling interval: $pollIntervalSeconds seconds | Timeout: $maxJobMinutes min"
Write-Host "Results CSV: $csvPath"
Write-Host "==========================================`n"

# Confirm API availability before starting.
try {
    $health = Invoke-RestMethod -Uri "$apiBase/health" -Method Get -TimeoutSec 15
    Write-Host "API status: $($health.status)" -ForegroundColor Green
}
catch {
    Write-Host "API is unavailable. Start FastAPI before running this script." -ForegroundColor Red
    exit 1
}

function Get-PropOrZero {
    param($Obj, [string]$Name)
    if ($null -eq $Obj) { return 0 }
    $prop = $Obj.PSObject.Properties[$Name]
    if ($null -eq $prop -or $null -eq $prop.Value) { return 0 }
    return $prop.Value
}

for ($i = 0; $i -lt $journals.Count; $i++) {

    $journalUrl = $journals[$i]
    $journalNumber = $i + 1

    Write-Host "`n------------------------------------------" -ForegroundColor Cyan
    Write-Host "JOURNAL $journalNumber / $($journals.Count)" -ForegroundColor Cyan
    Write-Host $journalUrl
    Write-Host "------------------------------------------"

    $started = Get-Date
    $jobId = ""
    $finalStatus = "SUBMISSION_FAILED"
    $articlesDiscovered = 0
    $pdfsDownloaded = 0
    $keywordMatches = 0
    $validTitles = 0
    $validAuthors = 0
    $missingAuthorNames = 0
    $emailsFound = 0
    $emailsMatched = 0
    $unassignedEmails = 0
    $editorialEmails = 0
    $failedExtractions = 0
    $ocrPages = 0
    $firebaseSaved = 0
    $skippedExisting = 0
    $platform = ""
    $failureCategory = ""
    $searchStatus = ""
    $jobError = ""

    try {
        $body = @{
            journal_url = $journalUrl
            keyword = $keyword
            max_pages = $maxPages
            max_pdfs = $maxPdfs
            skip_existing = $skipExisting
            force_reprocess = $forceReprocess
        } | ConvertTo-Json

        $submission = Invoke-RestMethod `
            -Uri "$apiBase/api/v1/crawl/ojs" `
            -Method Post `
            -ContentType "application/json" `
            -Body $body `
            -TimeoutSec 60

        $jobId = $submission.job_id

        Write-Host "Job submitted: $jobId" -ForegroundColor Green
        Write-Host "Initial status: $($submission.status)"

        $consecutivePollErrors = 0

        while ($true) {
            $elapsedMinutes = ((Get-Date) - $started).TotalMinutes

            if ($elapsedMinutes -ge $maxJobMinutes) {
                Write-Host "Job exceeded $maxJobMinutes minutes. Recording timeout and continuing to next journal." -ForegroundColor Yellow
                $finalStatus = "POLLING_TIMEOUT"
                $jobError = "Job did not reach a terminal state within $maxJobMinutes minutes."
                break
            }

            try {
                $job = Invoke-RestMethod `
                    -Uri "$apiBase/api/v1/jobs/$jobId" `
                    -Method Get `
                    -TimeoutSec 30

                $consecutivePollErrors = 0
                $currentStatus = [string]$job.status

                Write-Host ("[{0}] {1} | Elapsed: {2:N1} min" -f `
                    (Get-Date -Format "HH:mm:ss"), `
                    $currentStatus, `
                    $elapsedMinutes)

                if ($currentStatus -in @("COMPLETED", "FAILED")) {
                    $finalStatus = $currentStatus
                    $articlesDiscovered = Get-PropOrZero $job "discovered_article_count"
                    $pdfsDownloaded = Get-PropOrZero $job "pdf_downloaded_count"
                    $keywordMatches = Get-PropOrZero $job "matching_pdf_count"
                    $validTitles = Get-PropOrZero $job "valid_titles_count"
                    $validAuthors = Get-PropOrZero $job "valid_authors_count"
                    $missingAuthorNames = Get-PropOrZero $job "missing_author_names_count"
                    $emailsFound = Get-PropOrZero $job "emails_found_count"
                    $emailsMatched = Get-PropOrZero $job "emails_matched_count"
                    $unassignedEmails = Get-PropOrZero $job "unassigned_emails_count"
                    $editorialEmails = Get-PropOrZero $job "editorial_emails_count"
                    $failedExtractions = Get-PropOrZero $job "failed_extractions_count"
                    $ocrPages = Get-PropOrZero $job "ocr_pages_processed"
                    $firebaseSaved = Get-PropOrZero $job "firebase_saved_count"
                    $skippedExisting = Get-PropOrZero $job "skipped_existing_count"
                    $platform = [string]$job.platform
                    $failureCategory = [string]$job.failure_category
                    $searchStatus = [string]$job.search_status
                    $jobError = [string]$job.error
                    break
                }
            }
            catch {
                $consecutivePollErrors++
                Write-Host "Status polling error ($consecutivePollErrors/10): $($_.Exception.Message)" -ForegroundColor Yellow

                if ($consecutivePollErrors -ge 10) {
                    Write-Host "Too many polling errors for this journal. Recording POLLING_ERROR and continuing." -ForegroundColor Yellow
                    $finalStatus = "POLLING_ERROR"
                    $jobError = $_.Exception.Message
                    break
                }
            }

            Start-Sleep -Seconds $pollIntervalSeconds
        }
    }
    catch {
        $jobError = $_.Exception.Message
        Write-Host "Submission failed: $jobError" -ForegroundColor Red
    }

    $elapsedMinutes = [math]::Round(((Get-Date) - $started).TotalMinutes, 2)

    $record = [PSCustomObject]@{
        JournalNumber      = $journalNumber
        JournalURL         = $journalUrl
        JobID              = $jobId
        Status             = $finalStatus
        ArticlesDiscovered = $articlesDiscovered
        PDFsDownloaded     = $pdfsDownloaded
        KeywordMatches     = $keywordMatches
        ValidTitles        = $validTitles
        ValidAuthors       = $validAuthors
        EmailsFound        = $emailsFound
        EmailsMatched      = $emailsMatched
        UnassignedEmails   = $unassignedEmails
        EditorialEmails    = $editorialEmails
        MissingAuthorNames = $missingAuthorNames
        FailedExtractions  = $failedExtractions
        OCRPages           = $ocrPages
        FirebaseSaved      = $firebaseSaved
        SkippedExisting    = $skippedExisting
        Platform           = $platform
        FailureCategory    = $failureCategory
        SearchStatus       = $searchStatus
        ElapsedMinutes     = $elapsedMinutes
        Error              = $jobError
    }

    $results.Add($record)

    # Save after every journal so progress is never lost.
    $results | Export-Csv -Path $csvPath -NoTypeInformation -Encoding UTF8

    if ($pauseBetweenJobsSeconds -gt 0 -and $journalNumber -lt $journals.Count) {
        Start-Sleep -Seconds $pauseBetweenJobsSeconds
    }

    Write-Host "`nJournal $journalNumber result:" -ForegroundColor Cyan
    $record | Format-List
}

Write-Host "`n==========================================" -ForegroundColor Cyan
Write-Host "             BATCH SUMMARY" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

$results | Format-Table JournalNumber, Status, ArticlesDiscovered, PDFsDownloaded, KeywordMatches, ValidTitles, ValidAuthors, EmailsFound, EmailsMatched, OCRPages, ElapsedMinutes -AutoSize

$completed = @($results | Where-Object Status -eq "COMPLETED").Count
$failed = @($results | Where-Object Status -ne "COMPLETED").Count

Write-Host "`nProcessed: $($results.Count) / $($journals.Count)"
Write-Host "Completed jobs: $completed"
Write-Host "Failed/Timed-out jobs: $failed"
Write-Host "Total PDFs downloaded: $(($results | Measure-Object -Property PDFsDownloaded -Sum).Sum)"
Write-Host "Total existing articles skipped: $(($results | Measure-Object -Property SkippedExisting -Sum).Sum)"
Write-Host "Total valid titles: $(($results | Measure-Object -Property ValidTitles -Sum).Sum)"
Write-Host "Total valid authors: $(($results | Measure-Object -Property ValidAuthors -Sum).Sum)"
Write-Host "Total emails found: $(($results | Measure-Object -Property EmailsFound -Sum).Sum)"
Write-Host "Total emails matched: $(($results | Measure-Object -Property EmailsMatched -Sum).Sum)"
Write-Host "Total failed extractions: $(($results | Measure-Object -Property FailedExtractions -Sum).Sum)"
Write-Host "CSV report: $csvPath" -ForegroundColor Green
Write-Host "Batch processing finished." -ForegroundColor Green
