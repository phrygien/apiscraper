<?php

namespace App\Services;

use Facebook\WebDriver\Chrome\ChromeOptions;
use Facebook\WebDriver\Chrome\ChromeDriver;
use Facebook\WebDriver\Remote\DesiredCapabilities;
use Facebook\WebDriver\Remote\RemoteWebDriver;
use Facebook\WebDriver\WebDriverBy;
use App\Models\ScrapedProduct;
use Laravel\Dusk\Browser;

class ParfumdoScraperService
{
    protected $driver;
    public $web_site_id;

    public function __construct($selenium_instance){
        $options = new ChromeOptions();
        $options->addArguments(explode(',', env('CHROME_OPTION')));

        $capabilities = DesiredCapabilities::chrome();
        $capabilities->setCapability(ChromeOptions::CAPABILITY, $options);

        $this->driver = RemoteWebDriver::create($selenium_instance, $capabilities);
        $this->web_site_id = 1;

        echo "start with ".$selenium_instance." [".env('CHROME_OPTION')."] \n";
    }

    public function scrape($route, $reference){
        set_time_limit(300000); 

        $baseUrl = 'https://www.parfumdo.com';
        $this->driver->get($baseUrl.$route);

        sleep(4); // Attendre le chargement des nouveaux produits

        $closecookiepopup = $this->driver->findElement(WebDriverBy::cssSelector('#e-rgpd-allRefused'));
        if($closecookiepopup){
            $closecookiepopup->click();
        }

        sleep(2);

        $closecookiepopup2s = $this->driver->findElements(WebDriverBy::cssSelector('.popin-center-middle-btn-close.btn-notifSimple-42-success.popin-generic-action-close.can-close-popin'));
        if(count($closecookiepopup2s) > 0){
            $closecookiepopup2 = $this->driver->findElement(WebDriverBy::cssSelector('.popin-center-middle-btn-close.btn-notifSimple-42-success.popin-generic-action-close.can-close-popin'));
            $closecookiepopup2->click();
        }

        // Cliquez sur "Show More" jusqu'à ce qu'il disparaisse
        while (true) {
            try {
                $showMoreButton = $this->driver->findElement(WebDriverBy::cssSelector('.see-more-products.btn.next.gl-abso-wrap-container.gl-toggle-mode'));

                if ($showMoreButton->isDisplayed()) {
                    $showMoreButton->click();
                    sleep(12); // Attendre le chargement des nouveaux produits
                    echo "show more \n";
                } else {
                    break;
                }
            } catch (\Exception $e) {
                break; // Sortir de la boucle si le bouton n'existe plus
            }
        }

        sleep(2);

        // Récupérer tous les produits
        $products = $this->driver->findElements(WebDriverBy::cssSelector('.list-product-item'));

        foreach ($products as $product) {
            try {
                // Vendor (Marque)
                $vendor = $product->findElement(WebDriverBy::cssSelector('.product-brand'))->getText();

                // Nom du produit
                $productName = $product->findElement(WebDriverBy::cssSelector('.product-category'))->getText();

                // Type du produit
                $productType = $product->findElement(WebDriverBy::cssSelector('.product-name'))->getText();

                // Lien vers la page du produit
                $productLink = $product->findElement(WebDriverBy::cssSelector('.product-link'))->getAttribute('href');

                // Afficher les infos
                echo "Vendor: $vendor | Nom: $productName | Type: $productType | Lien: $productLink \n";

                // Aller dans la page produit
                $this->scrapeProduct($productLink, $reference, $vendor, $productName, $productType, $productLink);
                
            } catch (\Exception $e) {
                echo $e->getMessage();
                //echo "Erreur lors de la récupération des données d'un produit.\n";
            }
        }

        $this->driver->quit();
    }

    public function scrapeProduct($url, $reference, $vendor, $productName, $productType, $productLink){
        // Ouvrir un nouvel onglet et passer dessus
        $this->driver->executeScript("window.open('$url', '_blank');");
        sleep(2);
    
        // Récupérer tous les onglets ouverts
        $handles = $this->driver->getWindowHandles();
        $this->driver->switchTo()->window(end($handles)); // Basculer vers le dernier onglet ouvert
    
        try {
            sleep(5);
    
            // Vérifier si le produit existe déjà
            $existingProduct = ScrapedProduct::where('url', $url)->where('scrap_reference_id', $reference)->first();
            if (!$existingProduct) {
    
                // Scraper les variations de prix 
                $variationElements = $this->driver->findElements(WebDriverBy::cssSelector('.attribute_radio')); //variant selon text
                if(count($variationElements) != 0){
                    foreach ($variationElements as $variation) {
                        try {
                            //if ($variation->findElement(WebDriverBy::cssSelector('.group_id.pdo-attribut-2'))->isDisplayed()) {
                            if (count($variation->findElements(WebDriverBy::cssSelector('.group_id.pdo-attribut-2'))) > 0) {
        
                                $variationName = $variation->findElement(WebDriverBy::cssSelector('.group_id.pdo-attribut-2'))->getText();
                                $variationPrice = $variation->findElement(WebDriverBy::cssSelector('.lcac-price'))->getAttribute("content");

                                $ean = $this->driver->executeScript(
                                        "return arguments[0].querySelector('span.hidden')?.textContent.trim();",
                                        [$variation]
                                    );

                                $variationPrice  = str_replace([",", "€", "$"], [".", "", ""], $variationPrice);

                                if($vendor == ""){
                                    $vendor = $this->driver->findElement(WebDriverBy::cssSelector('.page-heading-manuf-name.h1'))->getText();
                                    $productName = $this->driver->findElement(WebDriverBy::cssSelector('.product-title'))->getText();
                                    $productType = $this->driver->findElement(WebDriverBy::cssSelector('.sous-titre'))->getText();
                                }
                                
                                $image = "";
                                if(count($this->driver->findElements(WebDriverBy::cssSelector('.mc-elem.is-current img'))) > 0){
                                    $image = $this->driver->findElement(WebDriverBy::cssSelector('.mc-elem.is-current img'))->getAttribute('src');
                                }

                                echo "Variation: $variationName | Prix: $variationPrice € | image_url: $image | EAN: $ean \n";

                                ScrapedProduct::where('web_site_id',  $this->web_site_id)->where('ean',  $ean)->delete();
        
                                ScrapedProduct::create([
                                    'web_site_id' => $this->web_site_id, 
                                    'vendor' => $vendor, 
                                    'image_url' => $image, 
                                    'name' => $productName,
                                    'type' =>  $productType,
                                    'variation' => $variationName,
                                    'prix_ht' => $variationPrice,
                                    'currency' => '€',
                                    'url' => $url,
                                    'scrap_reference_id' => $reference,
                                    'ean' => $ean
                                ]);
                            }
                        } catch (\Exception $e) {
                            echo $e->getMessage()."<br>";
                        }
                    }
                }else{
                    $variationElements = $this->driver->findElements(WebDriverBy::cssSelector('.slick-slide')); //variant selon couleur
                    foreach($variationElements as $variation){
                        try{
                            if ($variation->findElement(WebDriverBy::cssSelector('.color_pick'))->isDisplayed()) {
        
                                $variationName = $variation->findElement(WebDriverBy::cssSelector('.color_pick'))->getAttribute("data-name");
                                $variationPrice = $variation->findElement(WebDriverBy::cssSelector('.color_pick'))->getAttribute("data-price");

                                $variationPrice  = str_replace([",", "€", "$"], [".", "", ""], $variationPrice);

                                if($vendor == ""){
                                    $vendor = $this->driver->findElement(WebDriverBy::cssSelector('.page-heading-manuf-name.h1'))->getText();
                                    $productName = $this->driver->findElement(WebDriverBy::cssSelector('.product-title'))->getText();
                                    $productType = $this->driver->findElement(WebDriverBy::cssSelector('.sous-titre'))->getText();
                                }

                                $image = "";
                                if(count($this->driver->findElements(WebDriverBy::cssSelector('.mc-elem.is-current img'))) > 0){
                                    $image = $this->driver->findElement(WebDriverBy::cssSelector('.mc-elem.is-current img'))->getAttribute('src');
                                }
                                
                                echo "Variation: $variationName | Prix: $variationPrice € | image_url: $image \n";
        
                                ScrapedProduct::create([
                                    'web_site_id' => $this->web_site_id, 
                                    'vendor' => $vendor, 
                                    'image_url' => $image, 
                                    'name' => $productName,
                                    'type' =>  $productType,
                                    'variation' => $variationName,
                                    'prix_ht' => $variationPrice,
                                    'currency' => '€',
                                    'url' => $url,
                                    'scrap_reference_id' => $reference
                                ]);
                            }
                        }catch(\Exception $e){
                            echo $e->getMessage()."<br>";
                        }
                    }
                }
            }
    
        } catch (\Exception $e) {
            echo "Erreur produit: " . $e->getMessage();
        }
    
        // Fermer l'onglet et revenir à l'onglet principal
        $this->driver->close();
        $this->driver->switchTo()->window($handles[0]); // Revenir au premier onglet
    }
}
