USE DATABASE {{ snowflake_database }};
USE SCHEMA {{ snowflake_schema }};

create or replace view ACTIVE_CUSTOMERS(
	CUSTOMER_ID,
	FIRST_NAME,
	LAST_NAME,
	EMAIL,
	CITY,
	SALARY
) as
SELECT
    CUSTOMER_ID,
    FIRST_NAME,
    LAST_NAME,
    EMAIL,
    CITY,
    SALARY
FROM CUSTOMERS
WHERE IS_ACTIVE = TRUE;;
