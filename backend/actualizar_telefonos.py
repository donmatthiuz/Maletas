"""Asigna teléfonos del Excel a las direcciones 100 a 150 de MongoDB."""

import argparse
import os
import sys
from collections import Counter, deque
from pathlib import Path
from zipfile import BadZipFile

from dotenv import dotenv_values
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.services.address_directory import phone_key


DEFAULT_WORKBOOK = Path(__file__).resolve().parents[1] / "docs" / "Numeros_Aleatorios.xlsx"
ADDRESS_NUMBERS = range(100, 151)


def read_phones(path: Path) -> list[str]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        phones = []
        rows = workbook.worksheets[0].iter_rows(min_col=1, max_col=1, values_only=True)
        for row_number, (value,) in enumerate(rows, start=1):
            if value is None or not str(value).strip():
                continue
            phone = str(value).strip()
            if not phone.isdecimal() or not 7 <= len(phone) <= 15:
                raise ValueError(f"La celda A{row_number} debe contener un teléfono de 7 a 15 dígitos.")
            phones.append(phone)
        if not phones:
            raise ValueError("La columna A de la primera hoja está vacía.")
        return phones
    finally:
        workbook.close()


def assign_phones(collection, phones: list[str], apply: bool) -> None:
    addresses = {}
    used_phones = Counter()
    for document in collection.find({}, {"number": 1, "phone": 1, "phone_key": 1}):
        current_phone = phone_key(str(document.get("phone") or ""))
        stored_key = document.get("phone_key")
        used_phones[current_phone] += 1
        if isinstance(stored_key, str) and stored_key != current_phone:
            used_phones[stored_key] += 1
        if document.get("number") in ADDRESS_NUMBERS:
            addresses[document["number"]] = (document, current_phone)

    unique_phones = dict.fromkeys(phones)
    available = deque(phone for phone in unique_phones if phone not in used_phones)
    print(f"Repetidos en el Excel: {len(phones) - len(unique_phones)}.")
    print(f"Teléfonos del Excel que ya están en el directorio: {len(unique_phones) - len(available)}.")

    updated = 0
    for number in ADDRESS_NUMBERS:
        if number not in addresses:
            print(f"Dirección {number}: no existe.")
            continue

        document, current_phone = addresses[number]
        # Conservar los teléfonos únicos del Excel permite reanudar una ejecución parcial.
        if current_phone in unique_phones and used_phones[current_phone] == 1:
            print(f"Dirección {number}: ya tiene un teléfono único del Excel.")
            continue

        while available:
            phone = available[0]
            if apply:
                try:
                    result = collection.update_one(
                        {
                            "_id": document["_id"],
                            "number": number,
                            "phone": document.get("phone"),
                            "phone_key": document.get("phone_key"),
                        },
                        {"$set": {"phone": phone, "phone_key": phone}},
                    )
                except DuplicateKeyError:
                    print(f"Dirección {number}: el teléfono {phone} se ocupó durante la ejecución.")
                    available.popleft()
                    continue
                if not result.matched_count:
                    print(f"Dirección {number}: el registro cambió durante la ejecución.")
                    break

            print(f"Dirección {number}: {'actualizada a' if apply else 'se actualizaría a'} {phone}.")
            available.popleft()
            updated += 1
            break
        else:
            print(f"Dirección {number}: se agotaron los teléfonos disponibles.")

    summary = "Direcciones actualizadas" if apply else "Direcciones que se actualizarían"
    print(f"{summary}: {updated} de {len(ADDRESS_NUMBERS)}.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archivo", type=Path, default=DEFAULT_WORKBOOK, help="Archivo Excel de teléfonos.")
    parser.add_argument("--env-file", type=Path, help="Archivo con MONGO_URL y MONGO_DATABASE.")
    parser.add_argument("--aplicar", action="store_true", help="Guardar los cambios en MongoDB.")
    args = parser.parse_args()

    if args.env_file and not args.env_file.is_file():
        parser.error(f"No existe el archivo de configuración {args.env_file}.")
    config = dotenv_values(args.env_file) if args.env_file else os.environ
    mongo_url = config.get("MONGO_URL")
    if not mongo_url:
        parser.error("Define MONGO_URL o indica un archivo con --env-file.")
    database = config.get("MONGO_DATABASE") or "maletas"

    try:
        phones = read_phones(args.archivo)
    except (BadZipFile, InvalidFileException, OSError, ValueError) as exc:
        parser.exit(1, f"Error al leer el Excel: {exc}\n")

    mode = "Aplicando cambios" if args.aplicar else "Vista previa"
    print(f"{mode} en {database}.addresses.")
    try:
        with MongoClient(mongo_url, serverSelectionTimeoutMS=5000) as client:
            assign_phones(client[database].addresses, phones, args.aplicar)
    except PyMongoError as exc:
        print(f"MongoDB interrumpió la operación ({type(exc).__name__}).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
