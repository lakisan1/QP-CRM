# QP-CRM (Quotation-Price CRM) 🚀

**QP-CRM** stands for **Quotation-Price CRM**. It's a specialized system designed to manage the critical link between product pricing, client offers, and equipment rental contracts.

Built for small teams and individuals.\
Easy to use and customize.\
80% vibe code, 20% traditional code.\
I am a beginner so security is non-existent. **Only use in local network!**

App is in extra early development!\
Please open issues for any bugs or suggestions!

![Landing Page](README_Images/Menu/menu1.png)

## 📚 Guides

| Guide | What it covers |
|---|---|
| **[📦 Installation](INSTALL.md)** | First install with Docker — pulls the ready-made image from GitHub and starts (no build, 3 steps) |
| **[🔄 Updating](UPDATE.md)** | Update to a new version — one command (`./deploy.sh`), automatic backup, rollback; or fully automatic (Watchtower) |
| **[🐳 Docker operations](DOCKER.md)** | Volumes, logs, backup, nginx/HTTPS, test suite |
| **[🔌 API](README_API.md)** | REST API — auth (per-user API keys), endpoint index and focused docs |

## 🌟 Key Features

For a comprehensive list of all application features, check out the [Full Feature List](FEATURES.md).

A lot of options to create a custom sale price based on a lot of parameters.\
Easy to add photos to products.\
**Open source, free to use and modify as you wish. Fully local.**

### 🏷️ Pricing App
Manage your product catalog with precision. Calculate margins, track base costs, and visualize profit with color-coded alerts.
- **Dynamic Calculation**: Automatic rounding and margin-based pricing.
- **Flexible Product Search**: Product searches match without case, diacritics, punctuation or spaces — for example `ee25`, `EE-25` and `EE E25` all find `EE-E25`. The same normalized lookup is used on Products, Quick Update, Sale, offer product pickers and the API.
- **Price History**: Keep track of every price change over time.
- **Smart Price Prefill**: A new price for an existing product starts from its previous price. The first price for a new product prefills import %, warranty %, service %, and margin % from the brand; all other fields stay blank and must be entered explicitly (0 is allowed). Brand defaults are editable in Brands, with deterministic suggestions from price history.
- **Quick Price Update**: Update purchase prices and brand-level parameters for every product matching a brand/category filter, with a preview before applying.
- **Categories as Taxonomy**: Categories are used only for classification, filtering and search. Pricing defaults live on the brand and in each product's price history, not on categories.
- **Brand & Category Management**: Brands and Categories have inline add/edit forms with no separate search box. Typing in **Brand name** / **Category name** filters the table live and shows autocomplete suggestions; selecting a suggestion opens the matching record for editing. Edit mode shows a clear `Edit brand: …` / `Izmeni kategoriju: …` title and a blue **Save Edit** button, while add mode keeps the green **Save brand** / **Save category** button.
- **Cascading Filters**: On Products, Quick Update, Sale, the offer product picker and the Warehouse device table, the brand and category filters narrow each other — selecting a brand shows only that brand's categories, and selecting a category shows only brands that contain it.
- **Bulk Import/Export**: Import and Export your database with ease.
- **Price Comparison**: Compare prices of products or different offers.
- **Filters**: Advanced filtering for products or offers.
- **Date Format**: Customizable date format settings.

#### ➕ Add and edit Products and Prices
Seamlessly add products.
![Product List](README_Images/PriceApp/PriceList.png)

Easy price calculation and editing.
![Edit Price](README_Images/PriceApp/EditPrice.png)

Price defaults come from the brand and each product's previous price — categories are only for classification and filtering.

### 📄 Offer App
- **Professional PDF Offers**: Create styled quotations with items, discounts, payment/delivery terms, live NBS exchange rates and a ready-made PDF.
- **Product Picker**: The product search pickers show the product's **code** (`product_code`) after the name when it is set, instead of the internal id. Search still matches name, alias, code and numeric id; the code is shown only in the picker and is never copied into offer items or PDFs.
- **Flexible Discounts**: Per-item and global discounts, special discounts, VAT and product-level discount toggles.
- **Customer Directory & Templates**: Customer selection/prefill from the shared Imenik, reusable text presets, editable offer numbering and a duplicate-name guard.

### 👥 Contacts / Imenik
- **First-Step Contact Type**: A new contact must first be chosen as **Pravno lice (firma)** or **Fizičko lice**; the three-column form (Osnovni podaci / Lični podaci ili Firma / Kontakt podaci) appears only after that choice.
- **Roles Dropdown**: Roles are selected from a multi-select dropdown with **Client** preselected by default, instead of a row of checkboxes.
- **Contact Locations**: The “Dodaj lokaciju” form lives in its own card below the locations table, clearly separated from the list above.
- **Header Navigation**: The Imenik header carries only the Imenik tab; a new contact is created with the **+ Novi kontakt** button on the list page.

### 🛒 Sale / Pricelist
- **Read-Only Pricelist**: Live selling prices with current price date, optional website/manufacturer links and promotional price columns.
- **Search UI Parity**: The Sale search bar matches `/pricing/products` — a **Filteri** popover for brand/category, a search input with live results and count, multi-select item-type chips, the stale-price chip and a reset action at the bottom.

### ⚙️ Admin Panel
- **Unified Accounts & Access Control**: One login for the whole app, per-module grants, admin-managed passwords, CSRF protection and per-user API keys with an audit log.
- **Templates, Branding & Settings**: PDF template editor, company branding (logo/footer/favicon), offer defaults/mandatory fields, price settings, website sync and rent template administration.
- **Audit Log & Backups**: Every create/update/delete is recorded and filterable; one-click database/asset backup and restore utilities.

### 📦 Rent Module
- **Contract Lifecycle & Documents**: Contracts with client details, equipment lists and editable legal document templates with placeholder substitution.
- **Automatic Payment Schedules**: Amortization calculation with rates, downpayment, salvage value and a professional payment-plan PDF.
- **PDF & Email Workflow**: WeasyPrint PDFs with company branding, offer integration, email presets and a live document editor with dirty-state protection.

## 🚀 Quick Start

### 💻 Docker (recommended — Linux)

Fastest start: pull the ready-made image from GitHub and run. No build, no git needed.

```bash
# 1. download docker-compose.yml and .env.example from this repo into an empty folder
# 2. create .env from the example and fill in the 6 secret keys (instructions in the file)
cp .env.example .env
# 3. start
docker compose up -d
```

Detailed walkthrough with explanations: **[📦 INSTALL.md](INSTALL.md)**.

### 💻 Bare-metal (Linux/Ubuntu) — old way

1. **Download and extract** the project folder.
2. **Open your terminal** in the project folder.
3. **Run the setup script**:
```
   ./run_apps.sh
```
   *This script will automatically install everything you need and start the application.*

4. **Access the app**:
   Open your browser and go to: `http://localhost:5000`

### 📱 Using as a Chrome PWA (Recommended for Desktop)
For the best experience on your local network, we highly recommend installing the app as a **Chrome Progressive Web App (PWA)**. 

**Why use the PWA?**
- **Native feel**: It opens in its own window without browser tabs or an address bar distracting you.
- **Easy Access**: It gets its own icon on your desktop and taskbar.
- **Automatic Updates**: When the server updates, your app updates automatically on refresh, no need to reinstall!

**How to install the PWA:**
1. Open the app URL (e.g., `http://192.168.1.200:5000`) in **Google Chrome**.
2. At the very right side of the URL address bar. You will see a small icon that looks like a computer screen with a downward arrow.
3. Click it, name it what you like and select **Install**.
4. The app will immediately open in its own clean window!

#### ⚠️ Chrome PWA: Removing the "Not Secure" warning
Because PWAs usually require HTTPS, using a local IP might show a "Not secure" top bar. This bar can be annoying and requires more clicks when downloading PDFs and backups. To permanently remove it on your office computers:
1. Open Google Chrome on the client computer.
2. Copy and paste `chrome://flags/#unsafely-treat-insecure-origin-as-secure` into the address bar.
3. In the text box right below **"Insecure origins treated as secure"**, enter your app's exact local URL (including `http://`, e.g., `http://192.168.1.200:5000`).
4. Change the dropdown next to it from **Disabled** to **Enabled**.
5. Click the **Relaunch** button at the bottom right of Chrome.
6. Re-open your PWA. (If the warning still shows, uninstall the PWA and reinstall it from the browser).

### 🔄 How to Update

Docker deployment: **[🔄 UPDATE.md](UPDATE.md)** — in short:

```bash
./deploy.sh      # pulls the new image + automatic DB backup + restart + healthcheck
./rollback.sh    # (only if needed) returns to the previous version
```

Your data (users, passwords, offers, contracts, images) lives on disk OUTSIDE
the image — updates never lose it. Fully automatic updates are also possible
via Watchtower (setup in UPDATE.md, file `watchtower-compose.example.yml`).

Bare-metal (`run_apps.sh`) users: run the script again — it pulls the latest
code and restarts.

---

## 🔑 Default Credentials

Use these passwords to log in for the first time:

- **Admin Panel**: `Admin1` (change all passwords from admin panel)
- **Pricing App**: `Price1`
- **Offer App**: `Offer1`
- **Rent Module**: `Rent1`

---

## 🗺️ Roadmap

App is in early development!\
Please open issues for any bugs or suggestions!

Updates come based on [Timeline](https://github.com/users/lakisan1/projects/1/views/3).

---
