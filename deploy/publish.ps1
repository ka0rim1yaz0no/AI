param(
    [string] $Target = $env:AISSISTLY_SSH_TARGET,
    [switch] $FirstInstall,
    [switch] $UseBuiltFrontend,
    [switch] $StageOnly,
    [switch] $UpdateService,
    [switch] $UpdateNginx
)

$ErrorActionPreference = 'Stop'
if (!$Target) { throw 'Supply -Target user@your-vps or set AISSISTLY_SSH_TARGET before publishing.' }
$siteRoot = Split-Path -Parent $PSScriptRoot
$options = @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes')
Push-Location $siteRoot
try {
    if (!$UseBuiltFrontend) {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw 'The frontend build failed.' }
    }
    $archivePath = Join-Path ([IO.Path]::GetTempPath()) ('AISSISTLY-' + [Guid]::NewGuid().ToString('N') + '.tgz')
    $manifestPath = "$archivePath.manifest.json"
    $serverFiles = @(
        'server/tradelane_index.py', 'server/tradelane_research.py', 'server/tradelane_openai.py',
        'server/tradelane_shipping.py', 'server/tradelane_ebay.py', 'server/tradelane_identity.py', 'server/tradelane_pages.py', 'server/AISSISTLY_TradeLane_Access.json',
        'server/app.py', 'server/chat_history.py', 'server/conversation.py', 'server/directory.py',
        'server/evidence.py', 'server/source_quality.py', 'server/reference_checks.py', 'server/research.py',
        'server/product_grounding.py', 'server/product_investment.py', 'server/product_query_scope.py', 'server/category_shortlist.py', 'server/category_records.py', 'server/shortlist_profit.py', 'server/evidence_prices.py', 'server/photo_market_refs.py', 'server/investment_checks.py',
        'server/automatic_economics.py', 'server/import_decision.py', 'server/delivered_offers.py', 'server/product_variants.py', 'server/resale_economics.py', 'server/marketplace_fee_sources.py', 'server/auction_sale_sources.py',
        'server/completed_sale_records.py', 'server/duty_paid_merchants.py', 'server/reviewed_offer_records.py', 'server/mana_pool_sales.py', 'server/pango_sales.py',
        'server/ux_auction_export.py', 'server/tool_resale_records.py', 'server/cameraworth_sales.py', 'server/competitor_analysis.py',
        'server/equipment_seller_catalog.py',
        'server/domestic_checkout_records.py', 'server/domestic_ucp.py', 'server/delivery_scope.py',
        'server/domestic_delivery_lookup.py', 'server/shop_catalog.py',
        'server/checkout_merchants.py', 'server/beelle_offers.py', 'server/oshpark_shipping.py', 'server/postal_rates.py', 'server/sf_rates.py', 'server/dhl_rates.py',
        'server/us_excise.py', 'server/cn_commercial.py', 'server/oxo_us_tariff.py', 'server/hardware_supply.py',
        'server/alternate_sellers.py', 'server/record_math.py',
        'server/marketplace.py', 'server/ebay_listings.py', 'server/ebay_bestsellers.py', 'server/ebay_auto.py', 'server/manufacturer_releases.py',
        'server/aliexpress_offers.py', 'server/aliexpress_capture.py', 'server/shop_import_catalog.py',
        'server/product_prices.py', 'server/alibaba_search.py', 'server/alibaba_prices.py', 'server/alibaba_delivery.py', 'server/affiliate_price_search.py', 'server/affiliate_export.py', 'server/competitor_price_search.py',
        'server/ali_reference_prices.py', 'server/ali_public_catalog.py', 'server/ali_chart_catalog.py',
        'server/ali_dip_catalog.py', 'server/ali_options_discovery.py', 'server/ali_variant_tables.py',
        'server/ali_regular.py', 'server/ali_seller_search.py', 'server/ali_live_lookup.py', 'server/ali_live_offers.py',
        'server/ali_description_terms.py', 'server/ali_route_policy.py',
        'server/price_comparison.py', 'server/retail_competitors.py', 'server/ali_sourcing.py',
        'server/discovered_offers.py', 'server/shopping_intent.py', 'server/free_sold.py', 'server/sale_evidence.py',
        'server/manufacturer_search.py', 'server/manufacturer_public.py', 'server/manufacturer_price_guides.py', 'server/manufacturer_pricing.py', 'server/factory_delivery.py', 'server/factory_bundled_ddp.py',
        'server/factory_markets.py', 'server/factory_market_links.py', 'server/factory_store_records.py',
        'server/china_stores.py', 'server/store_location.py', 'server/ali_store_country.py',
        'server/AISSISTLY_Store_Locations.json', 'server/us_customs.py', 'server/cbp_exclusions.json',
        'server/cn_launch_marketplaces.py', 'server/cn_huawei_launches.py', 'server/cn_brand_social_launches.py',
        'server/analyst_model.py', 'server/analyst_advice.py', 'server/analyst_scenarios.py', 'server/AISSISTLY_Analyst_Model.json',
        'server/catalog_scope.py',
        'server/site_crawl.py', 'server/site_products.py', 'server/site_analysis.py', 'server/open_prices.py', 'server/municipal_sales.py', 'server/iowa_sales.py', 'server/pololu_shipping.py', 'server/county_sales.py', 'server/county_sales_cache.py', 'server/offer_language.py', 'server/china_trends.py', 'server/china_retail.py', 'server/china_wholesale.py',
        'server/marketplace_directory.py', 'server/woo_products.py', 'server/freight_worksheet.py', 'server/AISSISTLY_Marketplace_Reference_Directory.json', 'server/AISSISTLY_Marketplace_Reference_Directory.csv',
        'server/offer_comparison.py', 'server/trade_knowledge.py', 'server/AISSISTLY_Analyst_Knowledge.json',
        'server/trend_roundup.py', 'server/retail_scope.py', 'server/retail_taxonomy.py', 'server/cn_market_charts.py', 'server/cn_retail_charts.py', 'server/cn_weekly_charts.py',
        'server/cn_affiliate_boards.py', 'server/cn_taoke_charts.py', 'server/cn_diuji_charts.py', 'server/openai_provider.py',
        'server/sources.py', 'server/requirements-host.txt', 'server/AISSISTLY_Trade_Reference_Sources.json',
        'server/AISSISTLY_Product_Categories.json', 'server/AISSISTLY_Training_Sourcebook.json'
    )
    $distFiles = @(Get-ChildItem -LiteralPath 'dist' -File -Recurse | ForEach-Object {
        $_.FullName.Substring($siteRoot.Length + 1).Replace('\', '/')
    })
    $manifest = [ordered]@{}
    foreach ($relative in ($distFiles + $serverFiles)) {
        $manifest[$relative] = (Get-FileHash -Algorithm SHA256 -LiteralPath $relative).Hash.ToLowerInvariant()
    }
    [IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json))
    tar -czf $archivePath dist @serverFiles
    if ($LASTEXITCODE -ne 0) { throw 'Unable to package the release.' }
    $stageDir = (ssh @options $Target 'mktemp -d /tmp/aissistly.XXXXXXXXXX').Trim()
    if ($LASTEXITCODE -ne 0 -or $stageDir -notmatch '^/tmp/aissistly\.[A-Za-z0-9]+$') { throw 'Unable to prepare a private staging directory.' }
    scp @options -q -r deploy "${Target}:${stageDir}/"
    if ($LASTEXITCODE -ne 0) { throw 'Unable to send deploy scripts.' }
    scp @options -q $archivePath "${Target}:${stageDir}/release.tgz"
    if ($LASTEXITCODE -ne 0) { throw 'Unable to send release archive.' }
    scp @options -q $manifestPath "${Target}:${stageDir}/manifest.json"
    if ($LASTEXITCODE -ne 0) { throw 'Unable to send file checksums.' }
    ssh @options $Target "python3 $stageDir/deploy/check-release.py $stageDir/release.tgz $stageDir/manifest.json"
    if ($LASTEXITCODE -ne 0) { throw 'The staging manifest check failed.' }
    ssh @options $Target "python3 $stageDir/deploy/check-staged.py $stageDir/release.tgz"
    if ($LASTEXITCODE -ne 0) { throw 'The staged runtime failed its private chat and report checks.' }
    if ($StageOnly) {
        Write-Output "Staging verified: $stageDir"
        return
    }
    if ($FirstInstall) {
        ssh @options $Target "bash $stageDir/deploy/bootstrap.sh"
        if ($LASTEXITCODE -ne 0) { throw 'Runtime setup failed.' }
    } elseif ($UpdateService) {
        ssh @options $Target "install -m 0644 $stageDir/deploy/aissistly.service /etc/systemd/system/aissistly.service && systemctl daemon-reload"
        if ($LASTEXITCODE -ne 0) { throw 'The app service configuration could not be updated.' }
    }
    ssh @options $Target "bash $stageDir/deploy/release.sh $stageDir/release.tgz"
    if ($LASTEXITCODE -ne 0) { throw 'Release health check failed.' }
    if ($FirstInstall -or $UpdateNginx) {
        ssh @options $Target "bash $stageDir/deploy/https.sh"
        if ($LASTEXITCODE -ne 0) { throw 'TLS verification failed.' }
    }
    Write-Output "Published https://aissistly.srv1624366.hstgr.cloud/"
    Write-Output "Remote management scripts: $stageDir/deploy"
} finally {
    if ($manifestPath -and (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
        Remove-Item -LiteralPath $manifestPath
    }
    if ($archivePath -and (Test-Path -LiteralPath $archivePath -PathType Leaf)) {
        Remove-Item -LiteralPath $archivePath
    }
    Pop-Location
}
