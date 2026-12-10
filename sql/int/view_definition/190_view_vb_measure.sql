DROP VIEW IF EXISTS [dbo].[view_vb_measure_int];
GO

CREATE VIEW [dbo].[view_vb_measure_int] AS
WITH cleaned_source AS (
    SELECT DISTINCT
        t.SASA_Job_Output_Id AS view_id,
        TRIM(j.[value]) + '|' AS raw_value,
        REPLACE(REPLACE(REPLACE(REPLACE(TRIM(j.[value]) + '|', '||||', ''), '|||', ''), '||', ''), '|', '_') AS identifier_full,
        COALESCE(
            (
                SELECT STRING_AGG(val, '|' ) WITHIN GROUP (ORDER BY val)
                FROM (
                    SELECT DISTINCT TRIM(s.[value]) AS val
                    FROM STRING_SPLIT(REPLACE(ISNULL(t.Dimension_Hierarchie,'XXX'), ';', '|'), '|') s
                    WHERE TRIM(s.[value]) <> '' AND LEN(TRIM(s.[value])) <= 3
                ) AS vals
            ),
            'XXX'
        ) + '|' AS Cleaned_Dimension_Hierarchie
    FROM [dbo].[pipe_HDBDatenobjekte_int] t
    CROSS APPLY OPENJSON(
        '["' + REPLACE(REPLACE(t.Kennzahl_GGH_STK_BEB, '"','\"'), ';','","') + '"]'
    ) AS j
),
cleaned_lookup AS (
    SELECT DISTINCT
        h.CID,
        h.CubeLookupKennzahl,
        h.CubeLookupDimension,
        CASE
            WHEN RIGHT(TRIM(h.CubeLookupKennzahl),1)='|' THEN TRIM(h.CubeLookupKennzahl)
            ELSE TRIM(h.CubeLookupKennzahl)+'|'
        END AS CubeLookupKennzahlNorm,
        COALESCE(
            (
                SELECT STRING_AGG(val, '|' ) WITHIN GROUP (ORDER BY val)
                FROM (
                    SELECT DISTINCT TRIM(s.[value]) AS val
                    FROM STRING_SPLIT(REPLACE(ISNULL(h.CubeLookupDimension,''), ';', '|'), '|') s
                    WHERE TRIM(s.[value]) <> '' AND LEN(TRIM(s.[value])) <= 3
                ) AS vals
            ),
            'XXX'
        ) + '|' AS Cleaned_CubeLookupDimension
    FROM [dbo].[pipe_HDBCubeLookup_int] h
)
SELECT
    cs.view_id,
    LEFT(cs.raw_value, 3) AS identifier,
    cs.identifier_full,
    REPLACE(cl.CID,'CID_','') AS cube_id,
    CASE
        WHEN LEN(cs.identifier_full) = 3
            THEN h.Kennzahlname
        ELSE
            CONCAT_WS(
                ' / ',
                h.Kennzahlname,
                g1.Gruppencodename,
                g2.Gruppencodename
            )
    END AS name,
    CASE
        WHEN LEN(cs.identifier_full) = 3
            THEN h.Beschreibung
        ELSE
            CONCAT_WS(
                ' / ',
                h.Beschreibung,
                g1.Beschreibung,
                g2.Beschreibung
            )
    END AS description
FROM cleaned_source cs
JOIN cleaned_lookup cl
    ON cs.raw_value = cl.CubeLookupKennzahlNorm
   AND cs.Cleaned_Dimension_Hierarchie = cl.Cleaned_CubeLookupDimension
JOIN [dbo].[pipe_HDBCubeDefinition_int] c
    ON c.Kennzahl = LEFT(cs.raw_value, 3)
   AND c.CID = cl.CID
JOIN [dbo].[view_vb_source_int] s
    ON s.view_id = cs.view_id
   AND s.cube_id = REPLACE(cl.CID, 'CID_', '')
LEFT JOIN [dbo].[pipe_HDBKennzahlen_int] h
    ON h.KennzahlCode = LEFT(cs.raw_value, 3)
LEFT JOIN [dbo].[pipe_HDBGruppenliste_int] g1
    ON LEN(cs.identifier_full) >= 11
   AND g1.Gruppencode = SUBSTRING(cs.identifier_full, 5, 7)
LEFT JOIN [dbo].[pipe_HDBGruppenliste_int] g2
    ON LEN(cs.identifier_full) >= 19
   AND g2.Gruppencode = SUBSTRING(cs.identifier_full, 13, 7)

UNION ALL

SELECT
    D.SASA_Job_Output_Id as view_id, 
    C.Kennzahl as identifier, 
    CONCAT_WS('_',
        C.Kennzahl,
        NULLIF(C.GGH, ''),
        NULLIF(C.STK, ''),
        NULLIF(C.BEB, '')
    ) AS identifier_full,
    REPLACE(TRIM(cid.[value]), 'CID_', '') AS cube_id,
    CONCAT_WS(
        ' / ',
        K.Kennzahlname,
        F1.Filtername,
        F2.Filtername,
        F3.Filtername
        ) AS name,
    CONCAT_WS(
        ' / ',
        K.Beschreibung,
        F1.Filterbeschreibung,
        F2.Filterbeschreibung,
        F3.Filterbeschreibung
            ) AS description
FROM [dbo].[pipe_HDBCubeKZLookUp_int] C
CROSS APPLY STRING_SPLIT(C.CubeIds, ' ') AS cid
LEFT JOIN [dbo].[pipe_HDBDatenobjekte_int] D
    ON C.id = D.id
JOIN [dbo].[view_vb_source_int] s
    ON s.view_id = D.SASA_Job_Output_Id
   AND s.cube_id = REPLACE(TRIM(cid.[value]), 'CID_', '')
LEFT JOIN [dbo].[pipe_HDBKennzahlen_int] K
    ON C.Kennzahl = K.KennzahlCode
LEFT JOIN [dbo].[pipe_HDBFilter_int] F1
    ON C.BEB = F1.FilterId
LEFT JOIN [dbo].[pipe_HDBFilter_int] F2
    ON C.GGH = F2.FilterId
LEFT JOIN [dbo].[pipe_HDBFilter_int] F3
    ON C.STK = F3.FilterId
;