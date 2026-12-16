from typing import Any

from pipeline.base import Base, Environment

from ...interfaces.services import DbConnection
from .ld_view_model import (
    Attribute,
    BasicDimension,
    Filter,
    FilterOperation,
    LookupDimension,
    Source,
    View,
    ViewMetadata,
)


class LdViewBuilder(Base):
    def __init__(self, environment: Environment):
        super().__init__()
        self._environment = environment
        self._env = environment.name
        self._cache = {}

    def build_all(self, view_ids: set[str] | None = None) -> list[View]:
        views = []
        with self._environment.get_db_connection() as db_con:
            for view_dict in self._list_views(db_con):
                if view_ids is not None and view_dict["id"] not in view_ids:
                    continue
                view = LdViewBuilder._create_view_from_dict(view_dict)

                source_dict_list = self._list_sources_by_view_id(db_con, view.id)
                sources = [
                    LdViewBuilder._create_source_from_dict(source_dict)
                    for source_dict in source_dict_list
                ]

                static_dimension_dicts: list[dict[str, Any]] = [
                    {
                        "identifier": "ZEIT",
                        "name": "Key Zeit",
                        "label": "Zeit",
                        "description": "Zeitdimension",
                    },
                    {
                        "identifier": "RAUM",
                        "name": "Key Raum",
                        "label": "Raum",
                        "description": "Raumdimension",
                        "skip_lookups": True,
                    },
                ]

                if view.include_datenstatus:
                    static_dimension_dicts.append(
                        {
                            "identifier": "DATENSTATUS",
                            "name": "Datenstatus",
                            "description": "Datenstatus des Datenpunktes",
                            "path": [
                                "https://ld.stadt-zuerich.ch/statistics/property/STATUS",
                                "https://schema.org/name",
                            ],
                            "column": Attribute(
                                "Datenstatus (lang)",
                                "DATENSTATUS",
                                "Datenstatus des Datenpunktes",
                            ),
                            "skip_lookups": True,
                        }
                    )

                hierarchy_dict_list = self._list_hierarchies_by_view_id(db_con, view.id)
                dimension_identifiers_with_hierarchy = {
                    h["dimension"] for h in hierarchy_dict_list
                }

                dimension_dict_list = (
                    static_dimension_dicts
                    + self._list_dimensions_by_view_id(db_con, view.id)
                )
                for dimension_dict in dimension_dict_list:
                    view.dimensions.extend(
                        LdViewBuilder._create_dimensions_from_dimension_dict(
                            dimension_dict,
                            sources,
                            skip_lookups=dimension_dict.get("skip_lookups", False)
                            or dimension_dict["identifier"]
                            in dimension_identifiers_with_hierarchy,
                        )
                    )

                filter_dict_list = self._list_filters_by_view_id(db_con, view.id)
                for filter_dict in filter_dict_list:
                    _filter, dimension = self._create_filter_from_dict(
                        filter_dict, view.dimensions
                    )

                    if _filter is not None:
                        view.filters.append(_filter)

                    if dimension is not None:
                        view.dimensions.append(dimension)
                        if dimension.join.identifier == "RAUM":
                            view.dimensions.extend(
                                self._create_dimensions_from_hierarchy_dict(
                                    filter_dict, dimension.join, direct=True
                                )
                            )

                measurement_dict_list = self._list_measurements_by_view_id(
                    db_con, view.id
                )
                for measurement_dict in measurement_dict_list:
                    view.dimensions.append(
                        LdViewBuilder._create_measurement_from_dimension_dict(
                            measurement_dict, sources
                        )
                    )

                dimensions_by_name = {
                    d.identifier: d
                    for d in view.dimensions
                    if isinstance(d, BasicDimension)
                }

                hierarchies_by_dimension = {}
                for h in hierarchy_dict_list:
                    hierarchies_by_dimension.setdefault(h["dimension"], []).append(h)

                for dim_name, hierarchies in hierarchies_by_dimension.items():
                    parent_dimension = dimensions_by_name.get(dim_name)
                    if parent_dimension is None:
                        self.logger.warning(
                            f"Hierarchy references unknown dimension '{dim_name}', skipping."
                        )
                        continue
                    for hierarchy_dict in hierarchies:
                        view.dimensions.extend(
                            self._create_dimensions_from_hierarchy_dict(
                                hierarchy_dict, parent_dimension
                            )
                        )
                view.sort_and_numerate_dimensions()
                views.append(view)

        if view_ids is not None:
            self.logger.info(
                "Filtered to %d view(s) matching view_ids=%s",
                len(views),
                sorted(view_ids),
            )

        return views

    def _get_view_data(self, connection: DbConnection, view_name: str, view_id=None):
        cache_ident = view_name + "_" + str(view_id)
        if cache_ident in self._cache:
            return self._cache[cache_ident]

        _sql_view_name = self._environment.view_name(view_name)
        with connection.cursor() as cursor:
            query = f"SELECT * FROM {_sql_view_name}"
            cursor.execute(query)
            result = cursor.fetchall()
            if view_id is not None:
                result = [row for row in result if row["view_id"] == view_id]
            self._cache[cache_ident] = result
            return result

    ###### QUERIES #######
    def _list_views(self, connection: DbConnection) -> list:
        # id = viewId
        # name = like all attributes from Datenobjekte table
        # return [{"id":"WIR100OD100A", "name": "Haushaltseinkommen nach ...", "include_datenstatus": True}]
        return self._get_view_data(connection, "view_vb_view", None)

    def _list_sources_by_view_id(self, connection: DbConnection, view_id: str) -> list:
        """
        Example return value: [
            {"cube_id": "000610", "name": "Haushaltseinkommen 25%"},
            {"cube_id": "000609", "name": "Haushaltseinkommen 50%"}
        ]
        """
        return self._get_view_data(connection, "view_vb_source", view_id)

    def _list_filters_by_view_id(self, connection: DbConnection, view_id: str) -> list:
        """
        Example return value: [
            {"termset": "KreiseZH", "dimension": "RAUM"},
            {"termset": "Jahr", "dimension": "ZEIT"},
            {"termset": "HYTLevel1", "dimension": "HTY", "view_id": view_id},
        ]
        """
        return self._get_view_data(connection, "view_vb_filter", view_id)

    def _list_dimensions_by_view_id(self, connection: DbConnection, view_id) -> list:
        """
        Example return value: [
            # HTY|HYTLEVEL1
            {"identifier": "HTY", "name": "Haushaltstyp", "description": "Haushaltstyp nach Haushaltstyp 1"}
        ]
        """
        return self._get_view_data(connection, "view_vb_dimension", view_id)

    def _list_measurements_by_view_id(self, connection: DbConnection, view_id) -> list:
        """
        Example return value: [
            {"identifier": "HAE", "identifier_full": "HAE_GGH1400_STK1025", "cube_id": "000610", "name": "Haushaltsäquivalenzeinkommen / Steuerpflichtige Bevölkerung / 25%-Perzentil", "description": "Haushaltsäquivalenzeinkommen: Für die Berechnung wird die Haushaltsgrösse über die Äquivalenzskala ..."},
            {"identifier": "HAE", "identifier_full": "HAE_GGH1400_STK1050", "cube_id": "000609", "name": "Haushaltsäquivalenzeinkommen / Steuerpflichtige Bevölkerung / 50%-Perzentil", "description": "Haushaltsäquivalenzeinkommen: Für die Berechnung wird die Haushaltsgrösse über die Äquivalenzskala ..."}
        ]
        """
        return self._get_view_data(connection, "view_vb_measure", view_id)

    def _list_hierarchies_by_view_id(self, connection: DbConnection, view_id):
        """
        Example return value: [
            {"termset": "KreiseZH", "dimension": "RAUM"},
            {"termset": "QuartiereZH", "dimension": "RAUM"},
        ]
        """
        hierarchies = self._get_view_data(connection, "view_vb_room_hierarchy", view_id)
        existing_relations = self._get_existing_hierarchy_relations()
        filtered = [
            h
            for h in hierarchies
            if h["dimension"] == "RAUM" or h["termset"] in existing_relations
        ]
        if len(filtered) < len(hierarchies):
            skipped = [h["termset"] for h in hierarchies if h not in filtered]
            self.logger.warning(f"Skipping hierarchies with no data: {skipped}")
        return filtered

    def _get_existing_hierarchy_relations(self):
        with self._environment.get_db_connection() as connection:
            view = self._environment.view_name("view_dimension_hierarchy")
            with connection.cursor() as cursor:
                cursor.execute(f"SELECT DISTINCT hierarchie_relation FROM {view}")
                return {row["hierarchie_relation"] for row in cursor.fetchall()}

    ###### LOGIC ##########
    @staticmethod
    def _create_view_from_dict(view_dict) -> View:
        view = View(
            id=view_dict["id"], include_datenstatus=view_dict["include_datenstatus"]
        )

        metadata = ViewMetadata(
            author=view_dict["author"],
            legal_foundation=view_dict["legal_foundation"],
            data_type=view_dict["data_type"],
            version=view_dict["version"],
            description=view_dict["description"],
            name=view_dict["name"],
            alt_name=view_dict["alt_name"],
            metadata_creator=view_dict["metadata_creator"],
            accrual_periodicity=view_dict["accrual_periodicity"],
            spatial=view_dict["spatial"],
            issued=view_dict["issued"],
            publisher=view_dict["publisher"],
            theme=view_dict["theme"],
            keyword=view_dict["keyword"],
            license=view_dict["license"],
            usage_notes=view_dict["usage_notes"],
            dataquality=view_dict["dataquality"],
        )

        view.metadata = metadata
        return view

    @staticmethod
    def _create_source_from_dict(source_dict) -> Source:
        return Source(name=source_dict["name"], cube_id=source_dict["cube_id"])

    def _create_filter_from_dict(
        self, filter_dict: dict, dim_list: list
    ) -> tuple[Filter | None, LookupDimension | None]:
        basic_dimension: BasicDimension | None = next(
            (d for d in dim_list if d.identifier == filter_dict["dimension"].upper()),
            None,
        )

        if basic_dimension is None:
            self.logger.warning(
                f"View contains filter dimension {filter_dict['dimension']}, which is not in the list of dimensions"
            )
            return None, None

        filter_dimension = LookupDimension(
            identifier=f"FILTER_{filter_dict['termset'].upper()}",
            name=None,
            path=["https://schema.org/inDefinedTermSet"],
            column=None,
            join=basic_dimension,
        )
        filter_value = Filter(
            name=f"{filter_dict['termset']} is {filter_dict['dimension']}",
            argument=f"https://ld.stadt-zuerich.ch/statistics/termset/{filter_dict['termset']}",
            dimension=filter_dimension,
            operation=FilterOperation.EQ,
        )
        return filter_value, filter_dimension

    @staticmethod
    def _create_dimensions_from_dimension_dict(
        dimension_dict, sources, skip_lookups=False
    ) -> list:
        dimension = BasicDimension(
            identifier=dimension_dict["identifier"],
            name=dimension_dict["name"],
            path=dimension_dict.get("path")
            or [
                f"https://ld.stadt-zuerich.ch/statistics/property/{dimension_dict['identifier']}"
            ],
            column=dimension_dict.get("column"),
            sources=sources,
        )
        if skip_lookups:
            return [dimension]

        label = dimension_dict.get("label") or dimension_dict["name"]
        alang = Attribute(
            name=f"{label} (lang)",
            alternate_name=f"{dimension_dict['identifier']}_LANG",
            description=dimension_dict["description"],
        )

        acode = Attribute(
            name=f"{label} (code)",
            alternate_name=f"{dimension_dict['identifier']}_CODE",
            description=dimension_dict[
                "description"
            ],  # TODO add maybe more descriptive information
        )

        asort = Attribute(
            name=f"{label} (sort)",
            alternate_name=f"{dimension_dict['identifier']}_SORT",
            description=dimension_dict[
                "description"
            ],  # TODO add maybe more descriptive information
        )

        dlang = LookupDimension(
            f"{dimension_dict['identifier']}_LANG",
            None,
            ["https://schema.org/name"],
            alang,
            dimension,
        )
        dcode = LookupDimension(
            f"{dimension_dict['identifier']}_CODE",
            None,
            ["https://schema.org/termCode"],
            acode,
            dimension,
        )
        dsort = LookupDimension(
            f"{dimension_dict['identifier']}_SORT",
            None,
            ["https://schema.org/position"],
            asort,
            dimension,
        )

        if dimension_dict["identifier"] == "ZEIT":
            return [dimension, dlang, dcode]

        return [dimension, dlang, dcode, dsort]

    @staticmethod
    def _create_measurement_from_dimension_dict(measurement_dict, sources):
        source: Source | None = next(
            (s for s in sources if s.cube_id == measurement_dict["cube_id"]),
            None,
        )
        if source is None:
            available_cube_ids = sorted(s.cube_id for s in sources)
            raise ValueError(
                "Measurement references cube_id "
                f"{measurement_dict['cube_id']!r}, but no matching source exists. "
                f"Measurement identifier_full={measurement_dict.get('identifier_full')!r}; "
                f"available source cube_ids={available_cube_ids!r}"
            )

        attribute = Attribute(
            name=measurement_dict["name"],
            alternate_name=measurement_dict["identifier_full"],
            description=measurement_dict["description"],
        )

        dimension = BasicDimension(
            identifier=measurement_dict["identifier_full"],
            name=measurement_dict["name"],
            path=[
                f"https://ld.stadt-zuerich.ch/statistics/measure/{measurement_dict['identifier']}"
            ],
            column=attribute,
            sources=[source],
        )

        return dimension

    def _create_dimensions_from_hierarchy_dict(
        self, hierarchy_dict, parent_dimension, direct=False
    ):
        existing_relations = self._get_existing_hierarchy_relations()
        has_data = not direct and (
            parent_dimension.identifier == "RAUM"
            or hierarchy_dict["termset"] in existing_relations
        )
        prefix = f"{parent_dimension.identifier}_{hierarchy_dict['termset'].upper()}"
        alang = Attribute(
            name=f"{hierarchy_dict['termset']} (lang)",
            alternate_name=f"{prefix}_LANG",
            description=f"Name der Hierarchiestufe '{hierarchy_dict['termset']}', auf den sich der Datenpunkt bezieht.",
        )

        acode = Attribute(
            name=f"{hierarchy_dict['termset']} (code)",
            alternate_name=f"{prefix}_CODE",
            description=f"Code der Hierarchiestufe '{hierarchy_dict['termset']}', auf den sich der Datenpunkt bezieht.",
        )

        asort = Attribute(
            name=f"{hierarchy_dict['termset']} (sort)",
            alternate_name=f"{prefix}_SORT",
            description=f"Sortierungshilfe der Hierarchiestufe '{hierarchy_dict['termset']}', auf den sich der Datenpunkt bezieht.",
        )

        if has_data:
            dlang = LookupDimension(
                f"{prefix}_LANG",
                None,
                [
                    f"https://ld.stadt-zuerich.ch/schema/hierarchy/has{hierarchy_dict['termset']}",
                    "https://schema.org/name",
                ],
                alang,
                parent_dimension,
            )
            dcode = LookupDimension(
                f"{prefix}_CODE",
                None,
                [
                    f"https://ld.stadt-zuerich.ch/schema/hierarchy/has{hierarchy_dict['termset']}",
                    "https://schema.org/termCode",
                ],
                acode,
                parent_dimension,
            )
            dsort = LookupDimension(
                f"{prefix}_SORT",
                None,
                [
                    f"https://ld.stadt-zuerich.ch/schema/hierarchy/has{hierarchy_dict['termset']}",
                    "https://schema.org/position",
                ],
                asort,
                parent_dimension,
            )
        else:
            dlang = LookupDimension(
                f"{prefix}_LANG",
                None,
                ["https://schema.org/name"],
                alang,
                parent_dimension,
            )
            dcode = LookupDimension(
                f"{prefix}_CODE",
                None,
                ["https://schema.org/termCode"],
                acode,
                parent_dimension,
            )
            dsort = LookupDimension(
                f"{prefix}_SORT",
                None,
                ["https://schema.org/position"],
                asort,
                parent_dimension,
            )

        return [dlang, dcode, dsort]
