# SmartCargo AI API Gateway

Initial Spring Boot service for the SmartCargo AI backend. It includes the API shell, health endpoint, and local PostgreSQL connection configuration. No entities, tables, or authentication behavior are included yet.

## Requirements

- Java 17 or later
- Maven 3.6.3 or later

## Run

From this directory:

```sh
mvn spring-boot:run
```

The application listens on port `8080`. Check its status at:

```text
http://localhost:8080/api/health
```

## PostgreSQL configuration

The application defaults to `jdbc:postgresql://localhost:5432/smartcargo`. Supply the database username through `DB_USERNAME` and the password through `DB_PASSWORD`; neither credential has a personal default in the project configuration. `DB_URL` can override the connection URL. The password is empty if `DB_PASSWORD` is unset. Hibernate schema generation is disabled (`ddl-auto=none`), so starting the application will not create or modify tables.

Run the health endpoint test with:

```sh
mvn test
```

## Package layout

Application code is under `src/main/java/com/smartcargo/api`:

- `config` — application configuration
- `controller` — HTTP endpoints
- `service` — business logic
- `repository` — persistence interfaces
- `entity` — persistence models
- `dto` — API request and response types
- `exception` — application error types and handlers

The empty packages are reserved for later phases. PostgreSQL connection settings are prepared, but no entities, tables, schema migrations, or authentication behavior are included yet.
