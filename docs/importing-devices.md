# Importing devices from a CSV file

Instead of adding devices one at a time, the inventory can be filled from a spreadsheet. Open **Inventory** and choose
**Import from CSV**.

## 1. Get the template and upload your file

**Download the template**, fill it in with one device per row, save it as **CSV** (in a spreadsheet: Save As, then CSV),
and drop it on the page. The columns are:

| Column | What it holds |
|---|---|
| `type` | `firewall` or `panorama`. Empty means firewall |
| `host` | The management address, or a name that resolves to it. **The only required column** |
| `name` | A friendly name, normally the hostname |
| `serial`, `model` | For reference |
| `batch` | The batch the device belongs to, used when you choose *Use the batch column of the file* |
| `username` | The login for this device |
| `password` | Saved in the inventory file in plain text |
| `password_env` | The name of an environment variable that holds the password, so the password is not saved in the file |

Lines that start with `#` are ignored. Column names are recognized in common variations (`address`, `ip`, `hostname`,
`serial number`, `user`, ...), and the comma, semicolon and tab separators are all understood. Panoramas and firewalls can
be in the same file.

The template contains two sample rows with documentation addresses. They are reported as examples and left out until you
replace or delete them.

## 2. Review

The page reads the file and shows every row before anything changes, with what it would do:

| Result | Meaning |
|---|---|
| **New** | Not in the inventory yet |
| **Already there** | The address, or the serial number, is already in the inventory |
| **Listed twice** | The address appears earlier in the file; the later row is ignored |
| **Left out** | The row cannot be used, with the reason: no or invalid address, an address with a port, an unknown type, a serial number that the spreadsheet turned into a number such as `7.9E+11`, both a password and a password_env, an invalid environment variable name, an address already in the inventory as the other kind of device, or a batch used for both firewalls and Panoramas |

Rows can be searched and filtered. Passwords are never shown.

## 3. Decide where they go

Firewalls and Panoramas are decided **separately**, each in its own step, because they are kept in separate lists and
batches. For each kind:

* **Where they go:** a new batch (named by you), an existing batch, the batches named in the `batch` column (batches that
  do not exist yet are created), or no batch, listing the devices directly in the inventory.
* **Logins:**
  * *Use the logins in the file.* Devices without one are asked for the login when you run something.
  * *Do not save any login.* The username and password columns are ignored, so nothing secret is written to the inventory.
  * *Use one login for all of them,* with a password or an environment variable. It is saved on the new batch, or on
    each device otherwise. A row with its own login in the file keeps it.
* **Devices already in the inventory** (only shown when there are some): they are filled in where they are (name, serial number and model that
  the inventory lacks; saved logins are never changed), or filled in and also added to the batch.

The last step summarizes what will be written. **Import** writes it in one change, keeps the comments and layout of the
inventory file, saves the previous file as `.bak` next to it, and restores it if the result would not be a valid inventory.

## After the import

The page lists what was added, filled in and left as it was, and offers to check connectivity and logins of the new
devices. A file of up to about 5,000 devices (900 KB) can be imported at a time.
